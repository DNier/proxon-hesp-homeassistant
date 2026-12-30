# P2-Bedienung über Home Assistant prüfen

**Ausgangsstand 0.18.1 · Prüfplan für die P2 bis 1.0**

Für die vier BDE-Funktionen liegen 21 Änderungen über ein separates
Testprogramm vor. Die zwei späteren Änderungen der
[Wärmeelementfreigabe](#wärmeelementfreigabe-in-komfort) gehören zu einem
eigenen Versuch. Der Bedienweg in Home Assistant (HA) wurde offline geprüft.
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
| `select` · `bde_control_eco_level` | Eco Winter und Eco Sommer, feste Stufen 1 bis 4 | `0196` | `00E1` (Anforderung) |
| `number` · `bde_control_target` | Zentraler Sollwert in Komfort, 20,5 ↔ 21,0 °C | `0194` | `0227` |
| `switch` · `bde_control_boost` | Intensivlüftung in Komfort, Aus ↔ Ein | `019A`, vorher `0195` auf 30 Minuten prüfen | `01F8` Bit 6 und `00E1` |

Alle vier benötigen frische Werte, Verdichterstillstand und das Ventilwort
`25000000`. Für den Sollwert gelten 20,5–22 °C Raumtemperatur und Stufe 3.
Die übrigen Funktionen setzen 21,0 °C Solltemperatur voraus. Während der
Intensivlüftung sind die anderen drei Funktionen gesperrt. Beginnt der
Verdichter zu laufen, ist auch das Ausschalten über HA gesperrt.
Jeder Auftrag betrifft genau eine Einstellung.
[Bedingungen und Bestätigung in 0.18.1 (Englisch)](https://github.com/DNier/proxon-hesp-homeassistant/blob/v0.18.1/docs/BDE_CONTROLS_UI.md)

Meldet `0227` bereits den gewünschten zentralen Sollwert, braucht auch
das Ergebnis „Bereits eingestellt“ frische Rückmeldungen der Steuerung
(`0208 = 1a100080`) und beider Lüfter (`00D7`, jeweils 52 %). Ein
Widerspruch sperrt die [Bestätigung für Folgeschritte](../tests/test_bde_target_unchanged.py).
Der angezeigte Sollwert bleibt davon unabhängig.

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
- Für **Wärmeelemente (PTC) und aktive Kühlung** fehlt der Nachweis, welche
  Auswahl über einen Moduswechsel erhalten bleibt. In Komfort sind die
  [Kühlwahl](#kühlfreigabe-in-komfort) und die
  [Wärmeelementwahl](#wärmeelementfreigabe-in-komfort) getrennt belegt.
  Beide Freigaben einzeln über HA prüfen, zurücklesen und beim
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

### Bedienung ab 0.22.0

Die Zuordnung der Feststufen 1 bis 4 stützt sich auf die
[Eco-Bedienung in ioBroker](https://github.com/mkneppe/ioBroker.proxon-hesp/commit/4e051b448a8bf7a880ac354eec1efd605c2a479f)
und den direkten Wintervergleich 3 → 2 → 3. Im Sommermitschnitt passten
die vier regulären Reglerwörter bei 21 °C und stehendem Verdichter zu
25, 40, 52 und 100 Prozent an beiden Lüftern. Die Zuordnung gilt für die
Referenzanlage. Bei erneut geöffnetem Auto-Menü in Eco Winter standen
Anforderung und Regler ebenfalls auf 1, beide Lüfter bei 25 Prozent.
Es lag keine direkte Antwort auf `0196` für Auto vor. Die HA-Bedienung verlangt denselben Eco-Modus über den
gesamten Auftrag und eine passende Direktantwort vor und nach dem Stellen.
Eine Übersteuerung löst keine Nachregelung aus. Mit
`proxon_hesp.read_bde_eco_level` lassen sich gespeicherter Wert,
Anforderung und Reglerstufe auch bei laufendem Verdichter vergleichen.


### Auswertung für 0.22

Die [Auswertung der Luftstufen](../tools/audit_bde_eco.py) behandelt jeden
Export separat. 313 passive Exporte enthalten 312 unterschiedliche, teils
überlappende Fenster. Aus 130 Vorkommen von `0196` bleiben nach Abgleich
der UTC-Empfangszeitpunkte 19 Antworten. Die älteren Teilstichproben in
den [BDE-Belegen](BDE_READBACKS.md#p2-fan-level-readbacks) überschneiden
sich damit. Die 310 zusätzlichen Ereignisexporte enthalten dasselbe Fenster
und werden separat betrachtet.

Der [Zeitvergleich](../tests/test_eco_capture_clocks.py) prüft den Abstand
sowohl anhand der verstrichenen Zeit als auch anhand der verfügbaren
UTC-Zeitstempel. Maßgeblich ist der Empfang des letzten Teils einer Antwort.
Auch zwei Eingänge in derselben Millisekunde können auf verschiedenen
Seiten der Zeitgrenze liegen. Wenn die UTC-Angabe aussetzt oder wieder
einsetzt, beginnt ein neuer Abschnitt. Über solche Grenzen hinweg werden
weder Teilantworten zusammengesetzt noch frühere Stufen zugeordnet.
Bei rückläufiger UTC-Zeit verwirft die Auswertung die Zeitfolge.
Die erneute Auswertung derselben 313 Exporte ergab unverändert die
folgenden 19 unterschiedlichen Empfangszeitpunkte.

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

### Zeitvergleich bei Eco Winter 2 und 3

Im Mitschnitt des Wechsels 3 → 2 → 3 vom 26. Dezember enthielten 15 von
35 vollständigen Umläufen die 98 Telegramme der geprüften Referenzfolge.
20 Umläufe mit je 99 Telegrammen blieben außen vor. Darunter waren beide
Wechsel mit einer zusätzlichen Antwort zu `0196`.

Für den [passiven Vergleich](DIAGNOSTICS.md#zeitfenster-für-eco-winter)
wurde jeder der 15 Originalumläufe einzeln siebenmal wiederholt, gefolgt
von den ersten zwei Telegrammen. Nur die Zeitpunkte waren simuliert
(4,9 Sekunden pro Umlauf und 1 ms Verarbeitung). Drei Umläufe für
Anforderung 2 und zwei für Anforderung 3 ergaben jeweils vier vollständig
geschlossene Fenster in der richtigen Gruppe. Zwei weitere Eco-Umläufe
mit abweichendem Ventilmuster sowie alle acht Komfort-Umläufe ergaben
keinen Treffer. Das prüft die Messwertzuordnung. Eine reale Möglichkeit
zur Bedienung lässt sich daraus nicht ableiten.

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

Bei der Wiedergabe des Eco-Winter-Wechsels vom 26. Dezember zeigte HA
die unmittelbar bestätigten Stufen 3 → 2 → 3 im Luftstufenvergleich.
Zu den Zeitpunkten mit allen drei Werten stimmten sie jeweils überein.
Beim Wechsel selbst lief die Reglerstufe kurz hinter der Anforderung
her. Im Heizlauf vom 2. Dezember, bei der Intensivlüftung in Komfort
und an den sechs Prüfpunkten in Eco Sommer erschien keine gespeicherte
Stufe im Vergleich. Diese Wiedergabe nutzt die vorhandenen Aufnahmen.

Die Simulation deckt auch die drei anderen Kombinationen ab. Die
gespeicherte Stufe passt nur zur Anforderung, nur zum Regler oder zu
keiner der beiden Meldungen. Diese Fälle sind Softwaretests. Sie belegen
keine Ursache für eine Abweichung am Gerät.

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

Die [Tests zur Empfangsreihenfolge](../tests/test_fan_receipt_order.py)
prüfen verspätete Antworten sowie geteilte und ungültige Intensivmeldungen.
Ergänzend wurden drei vorhandene HA-Ausschnitte jeweils einzeln mit ihren
ursprünglichen Empfangsabständen in einer Simulation abgespielt. Die Paare
in der mittleren Spalte zeigen Anforderung und Reglerstufe.

| Ausschnitt | Verlauf der beiden Stufen | Bestätigte Eco-Wahl |
|---|---|---|
| Eco Winter | 3/3 → 2/3 → 2/2 → 3/2 → 3/3 | 3 → 2 → 3 |
| Intensivlüftung in Komfort | 3/3 → 4/3 → 4/4 → 3/4 → 3/3 | keine |
| Nachlauf in Komfort | 3/3 | keine |

Die Wiedergabe erzeugte keine ausgehenden Befehle. Die 4 bei
Intensivlüftung belegt weder eine feste Eco-Stufe 4 noch Auto.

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
auf `0196` die gespeicherte Stufe 1 bis 4 belegen. Dazu müssen auf derselben
gebundenen P2 bereits vor dieser Antwort derselbe Eco-Modus, Intensivlüftung Aus,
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
   vergleichen. Für die HA-Abnahme sind die Wechsel der Feststufen
   einschließlich 2 ↔ 3 in Eco Winter noch offen.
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

### Kühlfreigabe in Komfort

Am 28. Dezember 2026 wurde an der Referenz-P2 jeweils nur eine Antwort
im Komfort-Dialog verändert. Stufe 3 und der zentrale Sollwert blieben
gleich. Die Werte sind als Bytes in Busreihenfolge angegeben.

| Wärmeelemente | Aktiver Kühlbetrieb | Direktantwort `124000/022A/2` | Meldung `118000/022C/2` |
|---|---|---|---|
| Ja | Ja | `0100` | `0100` |
| Ja | Nein | `0000` | `0000` |
| Ja | Ja | `0100` | `0100` |
| Nein | Ja | `0100` | `0100` |
| Ja | Ja | `0100` | `0100` |

Bei einem weiteren Vergleich Komfort → Eco Winter → Komfort wechselten
beide Werte von 1 auf 0 und zurück. In Eco Winter gab es keine separate
Frage zur Kühlung. Beim Zurückwechseln wurde Ja erneut gewählt.
Ob eine ausgelassene Freigabe erhalten bleibt, ist weiterhin offen.
Die kurze PTC-Sperre während eines laufenden Heizzyklus genügt auch
nicht, um ein verzögertes Verhalten der Wärmeelemente auszuschließen.

Die [passive Diagnose](DIAGNOSTICS.md#kühlfreigabe-in-komfort) vergleicht
die Meldungen vor und nach einer Direktantwort in allen fünf Betriebsarten.
Nur in Komfort ist die Zuordnung zur Auswahl belegt. In 15 Mitschnitten
folgte `022C` bei 95 Paaren rund 96 bis 188 ms nach `020A`. Die Abstände
derselben Kennung lagen zwischen 4,88 und 5,25 Sekunden. Die gewählten
Zeitgrenzen sind konservative Auswertungsregeln für diese Anlage.
Home Assistant kann beide Meldungen einer Runde zusammen empfangen.
Fehlt eine Nachbarmeldung oder verzögert sich ein Paar zu stark, bleiben
die Rohwerte separat sichtbar. [Offline-Tests](../tests/test_bde_cooling_observation.py)

Für vorhandene HA-Exporte zählt `python -m tools.audit_bde_modes <Exportdatei> …`
unter `direct_cooling` die Direktantworten und unter `cooling_between_reports`
die Folge Meldung davor / Direktantwort / Meldung danach pro Betriebsart.
Auch abweichende Werte bleiben für den Vergleich sichtbar. Überlappende
Aufnahmen unter `distinct_utc` vergleichen. In 15 Exporten zählten 17
Vorkommen als acht zeitlich verschiedene Direktantworten. Fünf waren
vollständig in Komfort eingerahmt, viermal 1/1/1 und einmal 0/0/0.
Davon hatten **vier** auch einen nachweislich rechtzeitigen Abschluss
in HA, dreimal 1/1/1 und einmal 0/0/0. Beim fünften Vergleich empfing
der separate Leser die Folgeanfrage nach rund 80 ms, HA erst nach
323 ms. Der Zeitstempel eines anderen Empfängers kann die Lücke in HA
nicht schließen.

`direct_cooling_closed` zählt die Antworten mit vollständiger Folge
`02D9` → `022A` → `02DF` im selben Export. `cooling_with_reply_window`
verlangt zusätzlich die beiden passenden Meldungspaare. Diese Teilmengen
werden nicht zu den bisherigen Zählern addiert. Ein längerer, überlappender
Export ergänzte in Eco Winter die nachfolgende Meldung zum Vergleich
0/0/0. In diesem Modus entfällt die Kühlfrage. Bei einem späteren
Versuch wiederholte sich die reguläre Anfrage `02D9` direkt nach der
Antwort. Ein späteres `02DF` kann diesen Versuch nicht mehr bestätigen.
Die [Vergleichstests](../tests/test_audit_bde_cooling.py) prüfen auch
geteilte Telegramme, Überlappungen und widersprüchliche Zeitstempel.

Bei der erneuten Auswertung von 20 teils überlappenden HA-Exporten
blieben zehn zeitlich verschiedene Direktantworten. Acht hatten einen
rechtzeitigen Abschluss. Bei fünf lag auch die gesamte Folge vom
Auslöser bis zum Abschluss zwischen den Meldungspaaren in Komfort,
viermal mit Ja und einmal mit Nein. Diese Zahlen enthalten die früheren
Vergleiche. Der längere Export mit Eco Winter ergänzt einen Vergleich
ohne auswählbare Kühlfreigabe. Die [Zeitprüfung](DIAGNOSTICS.md#kühlfreigabe-in-komfort)
verlangt, dass auch die Grenzen der Folge auf beiden Uhren passen.

### Gegenprobe zur Freigabe der Wärmeelemente

Am 28. Dezember 2026 lieferte `124000/025B/4` in Komfort bei beiden
Menüantworten dieselben Werte. Die Tabelle zählt zeitlich verschiedene
Direktantworten aus dem Katalog und den anschließenden Gegenproben.

| Direktantwort in Busreihenfolge | Wärmeelemente Ja | Wärmeelemente Nein | Wahl unbekannt |
|---|---:|---:|---:|
| `01000000` | 4 | 1 | 1 |
| `00000000` | 2 | 1 | 0 |

Eine weitere Anfrage blieb ohne Antwort. Bei allen neun Antworten
entsprachen alle vier Bytes der zeitnahen Meldung `118000/03B6/4`, die
ersten beiden auch `118007/0191/2` am PTC-Modul. Die gleich nummerierte
BDE-Antwort `124000/0191/2` betrifft die Betriebsart. Bei laufendem
Verdichter blieb `025B` im Vergleich Ja → Nein → Ja auf `01000000`.
Ein Bezug zum Betrieb ist plausibel. Das Wort belegt weder die gespeicherte
Wahl noch den Schaltzustand von PTC-Wohnen.

In Komfort bei 21 °C, Stufe 3 und stehendem Verdichter blieben die
Kühlfreigabe am BDE auf Ja und `118000/022C/2` auf `0100`. Bei den
einzeln abgefragten vier Byte langen BDE-Antworten auf Route `124000`
ergab sich folgender Vergleich.

| Kennung | Wärmeelemente Ja | Wärmeelemente Nein | Unterschiedliche Bits |
|---|---|---|---:|
| `0258` | `00000000` | `00000000` | 0 von 32 |
| `025B` | zweimal `00000000` | `00000000` | 0 von 32 |
| `0261` | `00000000` | `00000000` | 0 von 32 |
| `0262` | `00000000` | `00000000` | 0 von 32 |

Die drei Ruhewerte von `025B` stehen bereits in der ersten Tabelle.
Die übrigen sechs Antworten ergeben zusammen mit den neun bisherigen
Antworten 15 unterschiedliche Beobachtungen. Ein vor der Anfrage
abgebrochener Versuch zu `0261` zählt nicht. Bei den beiden Ja-Proben
von `025B` sowie den Nein-Proben von `0258` und `0262` war die unmittelbare
Nachprüfung wegen des Datenalters oder eines unterbrochenen Nachlaufs
eingeschränkt. Die Antworten ließen sich nachträglich im HA-Mitschnitt
bestätigen. Die Rückstellung auf Ja / Ja wurde am BDE bestätigt. Der
Dialog zeigt die bisher gespeicherte Wahl nicht an.

Ein separater Vergleich von acht Abschnitten mit 49 regelmäßigen
Meldungsarten prüfte 2.976 Bitpositionen in beiden Polaritäten. Kein
einzelnes Bit trennte die Wärmeelementwahl durchgängig. Zur Kühlwahl
passte nur `118000/022C/2` Bit 0. Das Ergebnis blieb gleich, wenn an
beiden Rändern drei oder fünf Sekunden entfielen. Das sind dieselben
Messfenster. Verzögerte Reaktionen und Kombinationen bleiben offen.

Die [HA-Tests](../tests/test_p2_mode_options.py) prüfen alle beobachteten
Werte und simulieren separat einen wechselnden Betriebszustand bei
unveränderter Wahl. Diese vier Adressen liefern keine eindeutige Freigabe.
Der vorgesehene Vergleich im selben Heizlauf wurde vor Beginn zugunsten
der getrennten Prüfung von `023F` und `028F` beendet.

### Wärmeelementfreigabe in Komfort

Bei Komfort, Luftstufe 3, 21 °C und stehendem Verdichter folgten beide
Direktantworten der manuellen Wärmeelementwahl Ja → Nein → Ja.
Beim getrennten Wechsel der Kühlwahl blieben beide auf Ja und nur
die Kühlmeldung `118000/022C/2` wechselte. Die Abschlusswerte des
ersten Vergleichs sind zugleich die Ausgangswerte des zweiten.

Am 28. Dezember 2026 schrieb der externe Testclient ausschließlich
`023F`. Er stellte den Ausgangswert nach 14,6985 s wieder her.
Die Zeit ist ein Messwert dieses Versuchs. Daraus folgt keine automatische
Rückstellung für die Integration. Die Tabelle zeigt Bytes in Busreihenfolge.

| Schritt | Quittung | `124000/023F/2` | `124000/028F/2` |
|---|---|---|---|
| Ausgangswert | entfällt | `0100` | `0100` |
| Wärmeelemente Nein | `13C000/023F/0` | `0000` | `0000` |
| Wärmeelemente Ja | `13C000/023F/0` | `0100` | `0100` |

Die [Offline-Prüfung](../custom_components/proxon_hesp/hesp/bde_ptc.py)
vergleicht pro Änderung zwei Ausgangswerte, eine leere Quittung für
`023F` und zwei neue Direktantworten in fünf aufeinanderfolgenden
Umläufen derselben Verbindung. Die mittleren zwei Lesungen zählen nur
einmal. Die Antworten kamen zeitversetzt. Ob `028F` unabhängig speichert
oder selbst beschreibbar ist, bleibt offen. Bei fehlender, verspäteter
oder widersprüchlicher Rücklesung bleibt der Wechsel
[unbestätigt](../tests/test_bde_ptc.py).

Die Vorprüfung `review_ptc_baseline` verwendet nur die beiden
abgeschlossenen Leseumläufe und das unmittelbar folgende einzelne
Starttelegramm `02D9` derselben Verbindung. Beide Antworten müssen
übereinstimmen und genau `0000` oder `0100` enthalten. Das Alter der
Freigabe zählt ab der ersten Antwort. Der Vergleich braucht dafür weder
eine spätere Quittung noch den Ausgang des Stellversuchs.

Der Offline-Planer vergleicht diesen Ausgangswert mit dem reservierten
Auftrag. Eine abweichende Wahl am BDE beendet den Auftrag vor dem ersten
Stellversuch, auch wenn sie den gewünschten Wert bereits erfüllt. Ohne
separaten Nachweis der Betriebsart und der gespeicherten Kühlwahl bleibt
der Auftrag ebenfalls ungesendet. Die Vorprüfung erteilt kein Bedienrecht.

Der Vergleich bleibt an genau diesen Start auf derselben Verbindung
gebunden. Auch ein noch frisches Paar aus dem Versuch mit Komfort und
Kühlmeldung Ja darf keinen späteren Start und keine abweichende
Ausgangslage belegen. Eine zwischenzeitliche Gegenbedienung am BDE
beendet den Auftrag auch dann, wenn die reguläre Rückmeldung gleichzeitig
fehlt. [Vorprüfung](../tests/test_ptc_mode_confirmation.py) und
[Vorrang des Bedienteils](../tests/test_bde_mode_preservation.py)
werden getrennt geprüft.

Jeder Umlauf umfasst 98 reguläre Telegramme und eine Direktantwort.
Der Vergleich prüft elf Betriebswerte einschließlich Reglerstatus,
Ansteuerung beider Lüfter, Ventilstatus, `118007/0191` und `118000/03B6`.
Für den externen Versuch muss die protokollierte lokale Übergabe ab
`02D9` unter 1,5 ms bleiben und vor Eingang der Antwort abgeschlossen sein.
`02DF` muss nach 72 bis 95 ms und mindestens 12 ms nach der Antwort eintreffen.

Auch ohne den nächsten Start lässt sich ein unmöglicher letzter Umlauf
ausschließen. Zwischen zwei Starts liegen 4.750 bis 5.050 ms, zwischen
zwei aufeinanderfolgenden Telegrammen höchstens 350 ms. Das letzte
Telegramm muss deshalb mindestens 4.400 ms und weniger als 5.050 ms
nach dem Start eintreffen. Sobald der nächste Start vorliegt, gelten
beide Zeitgrenzen für den tatsächlichen Übergang.

Im passiven HA-Empfang fehlt das Zeitprotokoll des sendenden Clients.
`bde_ptc_pair` prüft dort nur das Antwortpaar und seinen Empfangskontext.
Das Ergebnis bestätigt weder einen Auftrag noch dessen Absender. Die
Zuordnung des Schreibziels stimmt mit [Martins Vergleich](https://github.com/mkneppe/ioBroker.proxon-hesp/pull/12#issuecomment-8157318285)
überein. Bei seinem Versuch quittierte das BDE auch einen Schreibversuch
an `028F`, obwohl beide Werte unverändert blieben. Die
[Gegenprobe an der Referenzanlage](https://github.com/mkneppe/ioBroker.proxon-hesp/pull/12#issuecomment-8162696372)
verwendete ausschließlich `023F` als Schreibziel. Für die HA-Prüfung
bleiben zwei getrennte Rücklesungen erforderlich.

Der [Auftragsplaner](../custom_components/proxon_hesp/hesp/bde_mode.py)
prüft offline zusätzlich, ob die Antworten zur selben Verbindung und zum
exakten Starttelegramm des vorgesehenen Stellversuchs gehören. Die Frist
von 30 Sekunden beginnt mit der ersten Rücklesung nach dem Stellversuch.
Ein einzelner Ja/Nein-Wert, ein altes Antwortpaar oder die Quittung allein
können den Schritt nicht abschließen. Nach einem unklaren Ergebnis bleibt
der versuchte Schritt offen und der Rest des Auftrags ungesendet. Späte
Antworten setzen den Auftrag nicht fort.

Die [Tests für Einzel- und Folgeaufträge](../tests/test_ptc_mode_confirmation.py)
verwenden vor dem simulierten Stellversuch das geprüfte Antwortpaar.
Für den Erfolgsfall ergänzen sie eine unabhängige Anzeige der Betriebsart
und der Kühlwahl sowie den abschließenden Vergleich aller drei Werte mit
simulierten Daten. Im Mitschnitt fehlt die direkte Kühlantwort.
Die [passive Diagnose](../tests/test_ptc_observation_continuity.py)
verwirft das alte Paar auch dann, wenn eine neue Quittung mit einem anderen
Telegramm zusammen eintrifft oder sich der Betriebskontext ändert.

Alle 13 Kühlmeldungen blieben auf `0100`. Eine direkte Kühlantwort
`022A` lag in diesem Versuch nicht vor. Das Abschlussprotokoll ordnet
die 1.290 Telegramme genau einmal dem parallelen HA-Empfang zu.
HA sendete keine Anwendungsdaten. Frühere LAN-Versuche erhielten
trotz TCP-Bestätigung keine BDE-Direktantwort. Der Versuch über WLAN
gelang. Die Ursache des Unterschieds ist offen.

Damit ist `023F` in dieser Konstellation als Schreibziel des externen
Clients bestätigt. Ab 0.21.0 nutzt der separat freizugebende
[HA-Schalter](BDE_CONTROLS_UI.md#heating-elements-in-comfort) dieses Ziel.
Er schreibt ausschließlich `023F`. Für HA fehlen die Geräteabnahme, die Prüfung
bei laufendem Verdichter und der Erhalt bei Moduswechsel und Neustart.
Die Freigabe allein belegt weder PTC-Wohnen noch Heizleistung.

#### Gemeinsame Prüfung der Freigaben in Komfort

Für den Offline-Vergleich gibt es eine [simulierte Messfolge](../tests/test_ptc_panel_trace.py).
Sie prüft, welche Aussagen sich treffen ließen, wenn dasselbe Protokoll
zusätzlich direkte Antworten zur Betriebsart und zur Kühlung enthielte.
Für die Referenz-P2 ist diese Folge am Gerät noch offen.

Der passive [HA-Vergleich](DIAGNOSTICS.md#gemeinsamer-vergleich-der-freigaben)
wertet jede Viererfolge für sich aus. Auch wenn die Einzelwerte beider
Freigaben passen, fehlt bei einem ausgelassenen Umlauf oder fehlender
direkter Betriebsart das gemeinsame Ergebnis. Das prüft der
[Empfangstest mit Home Assistant](../tests/test_ptc_passive_panel.py).
Beim früheren Versuch mit 1.290 Telegrammen fehlte die direkte Kühlantwort.
Eine erfolgreiche Änderung lässt sich nur mit weiteren Belegen zum
ausgelösten Auftrag beurteilen.

| Abschnitt | Unabhängig geprüfte Beobachtungen |
|---|---|
| Vor der Änderung | `0191` Komfort, `022A` Kühlung Ja, dann `023F` und `028F` mit identischer Wärmeelementwahl |
| Änderung | Genau eine Änderung an `023F` mit Quittung und zwei frischen, passenden Antworten von `023F` und `028F` |
| Danach | Vier neue Antworten wie vor der Änderung. Betriebsart und Kühlwahl müssen gleich geblieben sein. Beide Wärmeelementwerte müssen der neuen Wahl entsprechen. |

Die [Auswertung](../custom_components/proxon_hesp/hesp/bde_ptc.py)
prüft elf aufeinanderfolgende Umläufe und den nächsten Beginn. Die beiden
Ausgangswerte der Wärmeelemente zählen dabei nur einmal. Die Vorprüfung
nutzt ausschließlich Daten, die zum geplanten Start bereits vorlagen.
Ein Verbindungswechsel, ein fehlender Umlauf oder eine zurückgenommene
Auswahl verhindert die Bestätigung. Regelmäßige Meldungen dürfen
widersprechen, können aber keine fehlende Direktantwort ersetzen.
Die [HA-Simulation](../tests/test_bde_heat_ha.py) nutzt diese Folge für
beide Schaltrichtungen. Der gesonderte Leseabgleich endet bereits nach
den vier Ausgangsantworten und dem folgenden Umlaufbeginn.

#### Zeitfenster und Reihenfolge der Freigaben

Ein gelesener Wert kann gültig sein, obwohl der nächste Sendezeitpunkt
ungeeignet ist. Die [Offline-Prüfung](../tests/test_ptc_panel_window.py)
wertet aus den vier geprüften Umläufen jeweils die 98 regulären Telegramme
und anschließend den nächsten Umlaufbeginn aus. Die vier gesondert
geprüften Direktantworten zählen dabei nicht zur regulären Folge.
Für einen geplanten Stellversuch müssen unter anderem drei aufeinanderfolgende
Abstände vor dem Umlaufbeginn jeweils 14 bis 24 ms betragen. Das Fenster
gilt nur für diesen Beginn auf derselben Verbindung. Die abschließende
Rücklesung bleibt auch ohne weiteres Sendefenster auswertbar.

Der Vergleich im Mitschnitt nutzt eine Empfangszeit je Telegramm. Für
einen Auftrag aus Home Assistant fehlen damit noch die getrennte Prüfung
der Zustell- und Verarbeitungszeiten sowie die letzte Kontrolle direkt
vor dem Senden.

Wenn die Bestätigung den nächsten Umlaufbeginn benötigt, kann die
Wärmeelementfreigabe nur der letzte Schritt sein. Ab dem ersten Rücklesen
von `023F` folgen `028F`, vier abschließende
Abfragen, der Abschluss und frühestens dann ein eigener Umlauf für die
Folgeaktion. Selbst bei sieben Umläufen zu je 4,75 s und knapp 60 ms
Antwortzeit ist der erste Wert dann über 33,19 s alt. Er gilt höchstens
30 s. Für dieses Verfahren lehnt der Planer die Reihenfolge vor der
ersten Änderung ab. Die Reihenfolge wird niemals automatisch geändert.

#### Wärmeelemente und ein weiterer Schritt

Eine [getrennte Simulation](../tests/test_ptc_handover.py) untersucht
zwei Aufträge in Komfort bei zuvor freigegebener Kühlung. Auf die
Wärmeelementwahl folgt entweder der Wechsel zu Eco Winter oder das
Sperren der Kühlung. Die Tests geben dafür jeweils einen eigenen
Nachweis für die genaue Ausgangslage und Reihenfolge vor. In Home
Assistant ist keine dieser Kombinationen freigegeben.

1. Der Planer prüft beide Rechte und alle vier direkten Ablesungen vor
   dem ersten Versuch. Eine normale Freigabe der Reihenfolge allein
   genügt für das kürzere Verfahren nicht.
2. Auch hier müssen nach der Quittung beide Rücklesungen und vier
   unabhängige Abschlussablesungen vollständig vorliegen. Die Prüfung
   endet mit der letzten regulären Anfrage im elften Umlauf. Sie kann
   somit vor dem nächsten `02D9` abgeschlossen werden. Sie erteilt
   selbst noch kein Sendefenster.
3. Erst der nächste separat empfangene Umlaufbeginn erlaubt eine
   einmalige Prüfung des Folgeschritts. Die vier Umläufe müssen
   mit allen Telegrammen und Zeitstempeln zur vorherigen Bestätigung
   passen. Die Frist läuft ab der ersten Antwort auf `023F` weiter.
   Die zweite Antwortfolge setzt diese Frist nicht zurück.

Bei 4,9 s pro Umlauf und 22 ms bis zur ersten Antwort ist der Wert
nach sechs Umläufen 29,378 s alt. Ab genau 30 s endet der Auftrag.
Wenn die erste Änderung schon bestätigt ist, bleibt sie dokumentiert
und der zweite Schritt ungesendet. Fehlt bereits die rechtzeitige
erste Bestätigung, bleibt die Wirkung des ersten Schritts offen.
Ein Eingriff am BDE oder der Verlust eines Rechts verhindert den
Folgeschritt ebenfalls. Kein Schritt wird selbsttätig wiederholt.

Bei [umgekehrter Reihenfolge](../tests/test_ptc_prior_step.py) muss
die Ausgangslage für die spätere Wärmeelementprüfung erhalten bleiben.
Der bisher geprüfte Telegrammvergleich setzt Komfort und Kühlung Ja
voraus. Würde der erste Schritt diese Voraussetzungen aufheben,
bleibt der ganze Auftrag ungesendet. Die vier Ablesungen vor der
Wärmeelementwahl brauchen vier eigene Umläufe nach der vorigen
Rücklesung. Kein Umlauf kann für zwei Direktantworten zählen.

Die Simulation prüft weder die reale Zustellung aus HA noch die
Wirkung des zweiten Schritts am BDE. Für jede Kombination fehlen
der Gerätenachweis und die Kontrolle der ausgelassenen Einstellungen.

### Manuelle Wechsel in Eco Sommer und Ofenbetrieb

Bei zwei weiteren Vergleichen vom 28. Dezember zeigte der HA-Verlauf
zwischen den beiden Komfort-Phasen rund 92 Sekunden Eco Sommer und
234 Sekunden Ofenbetrieb. Am BDE wurde in Eco Sommer die Kühlung, im
Ofenbetrieb die Freigabe der Wärmeelemente mit Ja bestätigt. Nach beiden
Rückwechseln zeigte das BDE wieder Komfort, Stufe 3 und 21 °C. Beide
Freigaben wurden bei der Rückkehr ausdrücklich mit Ja bestätigt.

Diese Verläufe belegen die Anzeige nach manueller Bedienung. Sie enthalten
keinen unabhängigen Nachweis für eine ausgelassene Freigabe oder für einen
HA-Stellversuch. Die LED war in HA während Eco Sommer und zu Beginn des
Ofenbetriebs zeitweise nicht verfügbar. Auch bei den Ventilen gab es Lücken.
In diesen Abschnitten bleibt der jeweilige Schaltzustand offen.

### Alle fünf Betriebsarten am Bedienteil

Die beiden HA-Messfenster vom 28. Dezember enthalten unter den
70 ausgewählten Zustandswechseln zehn Moduswechsel,
fünf davon zurück nach Komfort. Eco Winter wurde zweimal
gewählt, Eco Sommer, Ofenbetrieb und Aus jeweils einmal. Die oben
beschriebenen Versuche sind darin enthalten. Die Anzeige nach manueller
Wahl stimmt in allen fünf Betriebsarten mit der bisherigen Zuordnung
von `020A` überein. Bei der Rückkehr wurden beide Freigaben ausdrücklich
mit Ja bestätigt. Ob eine ausgelassene Auswahl erhalten bliebe, ist offen.
Die Verläufe enthalten keine neuen Rohtelegramme.
Für die direkte Antwort `124000/0191/2` bleiben nur Komfort und Eco Winter
belegt.

Bei der [Referenz-P2 mit Kühlung](https://www.zimmermann-lueftung.de/fileadmin/user_upload/downloads/20200402-ZIM-Bedienung-PSerie-T300-V02.pdf#page=5)
bestimmt die Zielbetriebsart, welche Fragen das Bedienteil stellt.
Die [Diagnose](DIAGNOSTICS.md#betriebsart-und-freigaben) unterscheidet
die angebotenen Fragen von gespeicherten Werten. Die
[Vorprüfung](../tests/test_p2_mode_options.py) verwirft ausdrücklich
mitgegebene, im Ziel entfallende Optionen auch bei Nein oder unverändertem
Wert. Wird eine Option erst durch den Wechsel verfügbar, darf sie in
einem geprüften Ablauf erst nach der bestätigten Umschaltung folgen.

Im Ofenbetrieb waren die Wärmeelemente freigegeben. Bei leuchtender
grüner LED wurden PTC-Wohnen, MV Abtau und MV Heizen/Kühlen am BDE
mit Aus abgelesen. Bit 0 in `118000/03B6` und `118007/0191` wechselte
rund 137 bzw. 134 Sekunden vor dem Verdichterstart und 63 bzw. 61 Sekunden
nach seinem Stopp. Der Verdichter lief nach Rückkehr in Komfort noch rund
neun Minuten und zehn Sekunden weiter. Die LED in HA hängt im Ofenbetrieb
selbst von der Verdichterdrehzahl ab. Sie bestätigt daher weder unabhängig
den Verdichterlauf noch eine Aktivität von PTC-Wohnen. Ein natürlicher
Heizzyklus mit durchgehend gesperrten Wärmeelementen bleibt offen.
Die [getrennten HA-Wiedergaben](../tests/test_p2_mode_phases.py) prüfen
die beiden Eco-Winter-Phasen, Eco Sommer und Ofenbetrieb. Sie verwenden
gerundete Abstände und synthetische Statuswörter. Im Ofenbetrieb hängt
die HA-LED von der Verdichterdrehzahl ab. Sie ist dort kein unabhängiger
zweiter Beleg.

### Wiederanlauf nach Aus

Die Betriebsart Aus blieb 54,167 Sekunden gemeldet. Die Anforderung
wechselte auf 0, beide Drehzahlen sanken stark. Der HA-Verlauf belegt
keinen vollständigen Lüfterstillstand. Das Gateway blieb verbunden.
Der [Einfrierschutz](https://www.zimmermann-lueftung.de/fileadmin/user_upload/downloads/20200402-ZIM-Bedienung-PSerie-T300-V02.pdf#page=6)
bleibt ein Sonderfall der Betriebsart Aus.

| Seit der Meldung Komfort | Erneut gemeldet |
|---|---|
| 0,803 s | Anforderung Stufe 3 |
| 14,929 bis 14,930 s | Beide Ventile Aus |
| 64,014 s | Reglerstufe 3 |
| 64,020 s | Obere grüne LED Aus |

Bei der Nachprüfung waren alle 21 beobachteten Werte wieder verfügbar.
Der [HA-Test](../tests/test_p2_mode_return.py) stellt diese Abfolge
mit synthetischen Telegrammen nach. Die Rückkehr der einzelnen Werte hängt
von den jeweiligen Meldungen ab. Die gemessenen Abstände sind keine
Wartefristen. Die Ursache der Lücken lässt sich ohne zeitgleiche
Statuswörter `006C` und `0208` nicht aus dem Verlauf bestimmen.

Bei ausgewählter Referenz-P2 hebt ein gültiges, aber unbekanntes
`0208` die bisherige Reglerstufe sofort auf. Das gilt auch bei zwei
Statuswörtern im selben Empfangsblock. Die Anforderung und der Rohwert
bleiben verfügbar. Ein bekanntes Wort mit erforderlichem Zusatzkontext
braucht weiterhin die passenden Meldungen. Die
[Regression](../tests/test_p2_level_invalidation.py) prüft beide Reihenfolgen,
die Erholung und die Diagnose. Das Verhalten ohne Referenzprofil bleibt
unverändert.

### Verhalten im Entwicklungsstand

Die [Vorprüfung](../custom_components/proxon_hesp/hesp/bde_mode.py)
unterscheidet die HA-Berechtigung von der Einstellung am Gerät.
Der Plan lässt eine ausgelassene Freigabe unverändert. Ein ausdrücklich gewähltes Aus
ist eine eigene Vorgabe. Ein Wechsel benötigt einen belegten Ausgangszustand
und eine bestätigte Reihenfolge für genau diesen Übergang. Der Gegenweg
oder eine andere Kombination erfordert einen eigenen Nachweis.

Für [mehrteilige Aufträge](../tests/test_bde_mode_timing.py) prüft
der Offline-Planer den zeitlichen Ablauf jedes Schritts. Die Bestätigung
gehört zum konkreten Stellversuch auf derselben Verbindung. Für Betriebsart
und simulierte Kühlwahl müssen die Quittung, der vollständige zyklische
Abgleich innerhalb von 22 Sekunden und die separate Direktantwort mit
Abschluss innerhalb von 50 Sekunden zusammenpassen. Die Prüfung verlangt
durchgehend passende Umläufe. Ein einzelner Betriebsartwert genügt dafür
auch dann nicht, wenn er schon nach wenigen Sekunden erscheint.

Ein Folgeschritt darf erst nach der vorigen Bestätigung und in einem
neuen Zeitfenster beginnen. Er benötigt weiterhin alle früheren Nachweise.
Vom Beginn des letzten Rückleseumlaufs bis zum nächsten Stellversuch
muss der Offline-Planer jeden Umlaufstart (`02D9`) auf derselben Verbindung
beobachten. Der Abstand zweier aufeinanderfolgender Starts muss jeweils
4,75 bis 5,05 Sekunden betragen. Der Planer ergänzt keine fehlenden Zeitpunkte.

Nach der Rücklesung der Wärmeelementfreigabe gilt eine zusätzliche Prüfung.
Beginnt der nächste Stellversuch direkt im folgenden Umlauf, müssen zwischen
der letzten Anfrage des Kontrollumlaufs und dem nächsten `02D9` 14 bis 24 ms
liegen. Bei einem reinen Empfangsumlauf muss der Start nach der letzten
Anfrage und höchstens 350 ms später liegen.

Für den Folgeschritt gilt jede Direktantwort weniger als 30 Sekunden ab Empfang, bei
den Wärmeelementen zählt die erste der beiden Antworten. Ein späterer
Moduswechsel verlängert diese Frist nicht. Zeigt die unabhängige Ablesung
noch den Ausgangswert, bleibt das Ergebnis unbestätigt. War der Zielwert
schon sichtbar und wechselt zurück, hat die Gegenbedienung Vorrang.
In beiden Fällen endet der Auftrag ohne weiteren Schritt.

Die [Tests zur zeitlichen Reihenfolge](../tests/test_bde_mode_timing.py)
prüfen beide Richtungen. Meldet die unabhängige Ablesung den Zielwert
und folgt danach eine gültige Direktantwort mit dem Ausgangswert, hat
die Gegenbedienung Vorrang. Das gilt auch in umgekehrter Reihenfolge
der Quellen. Bei den Wärmeelementen müssen dafür beide Direktantworten
übereinstimmen. Zeigen alle Quellen weiterhin nur den Ausgangswert oder
ist die Reihenfolge der widersprechenden Werte unklar, bleibt die Wirkung
offen. Der Planer unterstellt dann keine Bedienung am BDE.

#### Nachweis unveränderter Freigaben

Ein Wechsel von Komfort auf Eco Winter kann erfolgreich quittiert sein,
während die zuvor gespeicherte Kühlwahl offen bleibt. In Eco Winter fehlt
die Menüfrage. Eine Kopie des bisherigen Werts mit aktualisierter Betriebsart
kann den Erhalt der Kühlwahl daher nicht bestätigen.

Der [Offline-Planer](../custom_components/proxon_hesp/hesp/bde_mode.py)
prüft vor und nach jedem Schritt drei unabhängige Angaben. Für die angezeigte
Betriebsart und die beiden gespeicherten Freigaben benötigt er jeweils
Quelle, Wert, Verbindung und Erfassungszeit. Das gilt auch für eine im
Zielmodus ausgeblendete oder ausdrücklich unverändert gewünschte Freigabe.

| Zeitpunkt | Erforderlicher Nachweis |
|---|---|
| Vor dem Stellversuch | Alle drei Angaben stammen aus derselben Verbindung, liegen vor dem Auslöser und sind einzeln jünger als 30 Sekunden. Fehlt eine Angabe, bleibt der Schritt ungesendet. |
| Beim Abschluss | Die Beobachtungen stammen aus der Zeit nach dem vollständigen zyklischen Abgleich. Bei den Wärmeelementen müssen sie nach der zweiten Direktantwort liegen. Der geänderte Wert braucht zusätzlich seine eigene Rücklesung. |
| Vor einem weiteren Schritt | Die bestätigten Angaben dürfen bei unverändertem Zustand bis zum eigenen Ablauf wiederverwendet werden. Ältere Beobachtungen dürfen sie nicht ersetzen. Die Frist früherer Direktantworten gilt weiter. |

Eine belegte Gegenbedienung hat auch bei verlorener Quittung Vorrang.
Ein unvollständiger Vergleich nach dem Stellversuch lässt dessen Wirkung
offen. Bereits bestätigte Schritte bleiben dokumentiert. Die Integration
wiederholt den Versuch nicht und stellt nichts selbsttätig zurück.

Die [Tests zum Erhalt](../tests/test_bde_mode_preservation.py) simulieren
alle 20 gerichteten Wechsel zwischen fünf Betriebsarten. Für jede der vier
Ausgangskombinationen prüfen sie beide Freigaben einzeln mit veraltetem
Wert. Die unabhängigen Beobachtungen sind Testdaten. Für die reale P2
fehlt weiterhin eine Quelle für das vollständige Wertepaar in den jeweiligen
Betriebsarten. Im Schreibversuch zu `023F` liegen 13 gleichlautende
`022C`-Meldungen vor. Sie ersetzen keine eigenständige Bestätigung der
gespeicherten Kühlwahl. Der HA-Schreibweg bleibt gesperrt.

#### Gemessene Zeiten beim Betriebsartwechsel

Die erneute Auswertung eines bereits gezählten Wechsels zeigt den
Unterschied zwischen Messwert und Freigabe für eine Folgeaktion.

| Übergang | Erstes passendes `020A` | Direkte Antwort `0191` | Umläufe außerhalb 4,75 bis 5,05 s |
|---|---:|---:|---:|
| Komfort → Eco Winter | 2,987 s | 14,729 s | 0 von 3 |
| Eco Winter → Komfort | 2,980 s | 41,440 s | 6 von 8 |

Die Zeitangaben beziehen sich auf das Starttelegramm des externen
Stellversuchs. Dieses Beispiel ist in den folgenden sechs Wechseln enthalten.

#### Statuswort beim Wechsel zwischen Komfort und Eco Winter

In drei vorhandenen Direktmitschnitten gab es je einen Hin- und Rückwechsel
bei stehendem Verdichter, Stufe 3, 21 °C und ausgeschalteter Intensivlüftung.
In allen sechs Fällen stand zwischen zwei aufeinanderfolgenden Meldungen
`118000/020A/2` jeweils genau ein `224000/006C/4`. Die letzten zwei
Umläufe vor und die ersten sechs ab der neuen Betriebsart ergaben in
Busreihenfolge immer dieselbe Folge.

| Abschnitt | Statuswörter `006C` |
|---|---|
| Vor dem Wechsel | `25000000` · `25000000` |
| Neue Betriebsart, Umläufe 1–3 | `65000000` · `65000000` · `45000000` |
| Neue Betriebsart, Umläufe 4–6 | `25000000` · `25000000` · `25000000` |

Beim Wechsel zu Eco Winter bestätigte die Direktantwort `0191` die
neue Betriebsart **3,170 bis 3,494 Sekunden vor** der ersten Rückkehr zu
`25000000`. Auf dem Rückweg kam die Antwort dreimal danach, zweimal
erst außerhalb der sechs Umläufe. Bei vier reinen Stufenwechseln über
`0196` blieb das Statuswort durchgehend auf `25000000`. Die Unterschiede
in Bit 5 und 6 belegen weder ein bestimmtes Ventil noch eine Freigabe.

Mit `python -m tools.audit_bde_modes --include-status <Exportdatei> …`
lassen sich die [Vergleiche](../tests/test_audit_bde_status.py) ohne
Gerätezugriff wiederholen. In 313 überlappenden HA-Exporten blieben nach
Abgleich der Empfangszeiten dieselben sechs Wechsel und 1.914 überlappende
Vergleichsfenster mit gleichbleibender Betriebsart. In keinem dieser
Vergleichsfenster trat die vollständige Folge auf.

- `status_order` prüft die Reihenfolge. `status_direct_order` ordnet im
  passenden 2+6-Fenster die erste passende Direktantwort ab dem neuen
  `020A` ein. `absent` bedeutet nur, dass sie in diesem Ausschnitt fehlt.
- `status_spacing` prüft die Abstände der Modusmeldungen. Vier der sechs
  HA-Fenster hielten den Höchstabstand von 6,5 Sekunden ein. `status_timed`
  verlangt zusätzlich getrennt datierte, ungeteilte Statusmeldungen.
  Diese Bedingung erfüllten alle sechs Direktaufzeichnungen. In den
  HA-Exporten fehlte bei jedem Wechsel mindestens ein getrennter Empfang.
- `status_context` prüft Reglerstufe, Intensivwort, Anforderung, beide
  Lüfterstellwerte, Verdichterdrehzahl und Sollwert. `status_context_timed`
  verlangt auch für diese Werte eindeutige Empfangszeiten in richtiger
  Reihenfolge und passende Abstände zwischen den Umläufen.

Eine Quittung und ein passendes `020A` erlauben keine Folgeaktion.
Im [simulierten Stellversuch](../tests/test_bde_transaction_blocks.py)
stoppen beide abweichenden Wörter den Auftrag vor der Rücklesung.
Die Freigabe für eine Bedienung in HA erfordert weiterhin `25000000`.
Aus den beobachteten Zeiten folgt keine feste Wartefrist. Offen bleiben
die Bedeutung der Übergangswerte und der Erhalt ausgelassener Freigaben.
Für die Kühlwahl gibt es weiterhin keinen freigegebenen Schreibweg.

#### Gegenproben in Home Assistant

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

Auch die BDE-Anzeige, die LED, die Luftstufe und die geschätzte
Rückwärmzahl verwenden für die regelmäßigen Messwerte den ersten
zugehörigen Empfang. Ein später eintreffendes Prüfbyte oder eine Wartezeit
im HA-Lesepuffer verlängert die jeweilige Gültigkeit nicht. Die
[Grenztests](../tests/test_bde_sample_age.py) trennen die Fristen der
Anzeigen von denen der zugrunde liegenden Sensoren. Bei der Rückwärmzahl
erfordern veraltete Betriebsdaten wieder eine volle stabile Minute.
Fehlen nur Temperaturen, reichen frische Temperaturwerte bei weiterhin
stabilem Betrieb.

Die [Offline-Tests](../tests/test_bde_mode_change.py) verwenden ausdrücklich
simulierte Fälle für fünf Betriebsarten, beide Schalter einzeln und gemeinsame
Änderungen. Sie prüfen alle angeforderten Rechte vorab, vor jedem Schritt
und bei dessen abschließender Bewertung. Das gilt auch für eine ausdrücklich
mitgegebene Freigabe, deren Wert unverändert bleiben soll.
Ein reservierter Schritt gilt erst nach erneuter Prüfung der Berechtigungen
und des Gerätezustands unmittelbar vor dem Stellversuch als begonnen.
Bei einem Abbruch davor bleiben alle noch ausstehenden Schritte ungesendet.
Eine Änderung am BDE beendet die Folge. Bei einer fehlenden oder widersprüchlichen
Rückmeldung bleiben bestätigte, unklare und ungesendete Schritte unterscheidbar.
Fehlt nur eine der beiden Freigaben, lautet der Abbruchgrund `missing`.
Bei einer gleichzeitig nachgewiesenen Abweichung hat `panel_change` Vorrang.
Eine zunächst unveränderte Anzeige kann verzögert sein. War der Zielwert
bereits sichtbar und wechselt die Anzeige zurück, bricht der Auftrag auch
bei fehlender Bestätigung ab. Ein späterer Erfolg setzt ihn nicht fort.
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
   Richtungen vergleichen. Vorher Ein und Aus getrennt prüfen. Entfällt
   eine Frage im Ziel, bei der Rückkehr vor der erneuten Bestätigung
   die gespeicherte Vorgabe prüfen. Eine erneute Wahl von Ja belegt
   keinen Erhalt. Für Eco Sommer, Ofen und Aus eigene Übergänge
   einschließlich Rückkehr untersuchen. Bei Aus den Nachlauf und
   Wiederanlauf mit vollständigen Telegrammen vergleichen.
4. Vor dem HA-Versuch die erwartete Einstellung nach jedem Einzelschritt
   festhalten. Rückkehr nur unter eindeutigen Bedingungen im freigegebenen
   Ablauf. Bei abweichender Anzeige, Störung, Gegenbedienung oder
   Empfangsverlust stoppen und den aktuellen Stand am BDE klären.

## Offline-Ergebnis für 0.20

### Dauer und Restzeit

Für das [Zahlenfeld in Home Assistant](../custom_components/proxon_hesp/number.py)
gilt im isolierten Aufbau der Auswahlbereich aus
[Zimmermann, Abschnitt D.4](https://www.zimmermann-lueftung.de/fileadmin/user_upload/downloads/20200402-ZIM-Bedienung-PSerie-T300-V02.pdf#page=7).
Das Menü am BDE der P2 bestätigt den Bereich für Komfort von 30 bis 120
Minuten in Schritten von fünf Minuten. Das sind 19 wählbare Werte.
Der Wert 31 aus dem [FWT-Beispiel](https://gist.github.com/mkneppe/71c6040ef9a5920e114922ae9170486b)
liegt außerhalb dieses Menüs. Die Angaben zum Menü belegen keinen
Schreibvorgang auf der P2.

Der [Auftrag](../custom_components/proxon_hesp/hesp/bde_preset.py)
liest die bisherige Vorwahl, stellt einmal nur `0195` und verlangt nach der
Quittung eine eigene passende Antwort. Die zyklischen Werte müssen dazu
weiterhin den gleichen Betriebszustand melden. Schalter und Vorwahl verwenden
dieselbe Einstellung für Intensivlüftung. Das Zahlenfeld zeigt nur den am
Bedienteil zurückgelesenen Wert. Eine neue Vorwahl verändert die geschätzte
Restzeit eines bereits begonnenen Laufs nicht.

Im [isolierten HA-Aufbau](../tests/test_bde_preset.py) stehen alle 19 Werte
zur Auswahl. An der P2 ist die Änderung
[30 → 35 → 30 Minuten](#vorwahl-über-home-assistant-am-30-dezember-2026)
über HA bestätigt. Die passive Auswertung erkennt diese beiden Vorwahlen.
Ein unterbrochener Auftrag wird nach einem Neustart nicht wiederholt.
Die zyklische Lüftermeldung allein bestätigt keine gespeicherte Vorwahl.

Die Sichtbeobachtung beim Wechsel von 120 auf 30 Minuten ist weiter unten
beschrieben. Eine Änderung der Vorwahl löst weder Start noch Stopp aus.
Die Anzeige trennt einen unbestätigten Code aus dem BDE-Menü von der
bestätigten Vorwahl und verwendet ihn nicht für die Restzeit.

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

Der [30-Minuten-Test in HA](../tests/test_boost_full_duration.py) simuliert
367 Ein-Meldungen und prüft alle 30 Minutengrenzen. Nach 1.800 Sekunden
bleibt die Lüftung eingeschaltet und die Restzeit wird unbekannt. Erst
die Aus-Meldung nach 1.800,970 Sekunden setzt sie auf null. Die Anforderung
der Stufe 3 folgt 109 ms später. Die Folge zwischen den Messpunkten ist
synthetisch. Sie ersetzt keinen vollständig beobachteten Gerätelauf.

Eine direkte Ein-Antwort auf `019A` schließt das Zeitfenster für die
Vorwahl. Eine Dauerantwort zwischen diesem Ein und der Bestätigung auf
`01F8` darf die bisherige Vorwahl weder ersetzen noch verjüngen.
Die [Archivauswertung](../tests/test_audit_bde_boost.py) trennt diese
Antworten ebenfalls von den eindeutig zugeordneten Werten.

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
Für die Zuordnung zählt der Empfangsblock, der das Telegramm abschließt.
Die Auswertung nutzt die vorhandene Zeitauflösung bis zur Mikrosekunde.
Bei 6,500000 Sekunden bleibt die Folge erhalten, bei 6,500001 Sekunden
beginnt eine neue. Die Vorwahl muss beim Start jünger als 30 Sekunden sein.
Liegen Laufzeit und UTC-Zeit vor, müssen beide die Grenzen einhalten.

Unter `preset_observations` stehen die Antworten nach Schaltzustand,
die letzte Antwort vor dem Start, während des Laufs und vor dem
nächsten Start. Unbestätigte Codes haben keine zugewiesene Einheit.
Die unterschiedlichen UTC-Zeitpunkte gelten je Zeile. Bei überlappenden
Fenstern kann derselbe Start mit und ohne Vorlauf erscheinen.
Die Zeilenzahlen dürfen deshalb nicht addiert werden.
Für die [optionale Anzeige in HA](DIAGNOSTICS.md#zeitstatus-und-sollwert)
genügt die zeitliche Nähe allein nicht.

Für den [Laufzeitvergleich](DIAGNOSTICS.md#passt-die-laufzeit-zur-vorwahl)
gelten strengere Bedingungen. Eine Vorwahl zählt nur als eigener,
vollständig datierter Empfangsblock nach einer eindeutigen Aus-Meldung.
Auch die HA-Diagnose wendet diese Regel an. Teilt sich eine vollständige
Antwort auf `0195` den Block mit weiteren Bytes, bleibt die beobachtete
Vorwahl im Laufbericht sichtbar. Für den Zeitvergleich fehlt dann die
Grundlage, bis vor dem Start eine neue einzelne Antwort eintrifft.
Während eines Laufs macht ein solcher Block den Vergleich der
zwischenzeitlichen Vorwahlen unsicher (`during: uncertain`). Eine
beim Start über HA bestätigte Dauer und die zugehörige Restzeitschätzung
bleiben bei einer gültigen Antwort mit 30 Minuten erhalten.
Nach einer geteilten Zustandsmeldung muss vor der Vorwahl erneut ein
vollständiges Aus vorliegen. Fällt die UTC-Zeit im Verlauf einer Aufnahme
weg oder kommt sie hinzu, trennt die Auswertung die Abschnitte. Weichen
die Urteile nach Laufzeit und UTC voneinander ab, lautet das Ergebnis
`clock_disagreement`. Die [Grenztests](../tests/test_audit_bde_boost.py)
prüfen beide Uhren bis auf eine Mikrosekunde.

In 313 Exporten erschienen 26 abgeschlossene Folgen. Elf Ausschnitte
enthielten eine separat datierte Vorwahl von 30 Minuten und einen kürzeren
Lauf. In 15 fehlte eine eindeutige Vergleichsbasis. Sieben davon enthielten
die Dauer zusammen mit anderen Telegrammen im selben Empfangsblock.
Unter `preset_observations.duration_comparisons` zählt jeder Ausschnitt.
`duration_by_utc` zählt jedes Paar aus erstem Ein und nachfolgendem erstem
Aus nur einmal. Es blieben **fünf Läufe**. Zwei waren eindeutig kürzer,
zwei ohne Vergleichsbasis und einer je nach verfügbarem Vorlauf
unterschiedlich belegt (`mixed_context`). Fenster ohne UTC erscheinen
getrennt unter `windows_without_utc`.

Keiner dieser Läufe belegt eine automatische Abschaltung nach 30 Minuten.
Die [Tests des Laufberichts](../tests/test_boost_duration_comparison.py)
und der [simulierte 30-Minuten-Lauf](../tests/test_boost_full_duration.py)
prüfen die Berechnung. Für den Vergleich dreier HA-Diagnosen akzeptiert
das [Prüfwerkzeug](../tools/verify_bde_boost.py) auch ältere Serien ohne
das neue Feld. In neueren Serien müssen alle drei Exporte das Feld
enthalten und der Abschluss muss zur bestätigten Vorwahl und den
gemessenen Grenzen passen.

Die Wiedergabe der gespeicherten Empfangsblöcke mit der aktuellen
Zeitprüfung ergab wieder 11.242 Meldungen auf `01F8`, davon 420 mit Ein.
Kein ausgewertetes Telegramm war über mehrere gespeicherte Blöcke verteilt.
Diese Exporte zeigen daher das reguläre Verhalten. Die [Tests mit dem
HA-Empfänger](../tests/test_bde_boost_delivery.py) teilen ein Telegramm
an jeder möglichen Bytegrenze und prüfen auch zusammengefasste und
verspätet verarbeitete Antworten. Empfangszeitpunkte der ursprünglichen
Netzwerkübergaben lassen sich aus den Exporten allein nicht rekonstruieren.

Für die Prüfung der Direktanzeigen blieben aus 661 Vorkommen in den
313 Exporten nach Abgleich von UTC-Zeit und Datenpunkt 105 verschiedene
Antworten auf der Route `124000`. Die Nutzdaten gleicher Vorkommen stimmten
überein. Davon betrafen zehn die Vorwahl `0195` und 24 den Zustand `019A`.
Bei simulierten Empfangszeiten zeigte HA alle 105 Antworten an, verwarf
die jeweils zurückdatierte Kopie und akzeptierte die nächste frische
Antwort. Diese Wiedergaben zählen als Softwareprüfung. Sie liefern keine
zusätzlichen Lüftungsläufe.

Die [Wiedergabe mit einem simulierten HA-Schalter](../tests/test_bde_ha_replay.py)
prüft direkte Rücklesung, regelmäßige Meldung, den ersten Minutenwechsel
und ein weiterhin gemeldetes Ein am rechnerischen Ende. Die
[Grenzfälle](../tests/test_bde_boost_timing.py) enthalten auch künstliche
Dauern für die Berechnung. Die Prüfung am Gerät bleibt auf die bekannte
Vorwahl von 30 Minuten beschränkt. Die veröffentlichte Integration sendet keinen Stellbefehl für die Dauer.

Nach dem begleiteten Nachweis aus Paket 4 und eigener Freigabe am BDE
eine zweite angebotene Vorwahl und die Rückkehr zur ersten vergleichen.
Für beide Vorwahlen Start, Zwischenstände, letzte Minute und automatisches
Ende mit der Anzeige abgleichen. Auch den manuellen Abbruch und eine geänderte
Vorwahl während eines Laufs getrennt prüfen. Bis dahin bleibt offen, wie genau
die Schätzung ist und wann eine geänderte Dauer am Gerät gilt.

Die Integration hält ab 0.19.1 für den
[Vorwahlvergleich](DIAGNOSTICS.md#vorwahl-über-zwei-starts-vergleichen)
die letzte Antwort vor dem Start, während des Laufs und vor dem
Folgestart getrennt fest. Die [Tests](../tests/test_boost_preset_comparison.py)
prüfen auch einen simulierten 30-Minuten-Lauf sowie den Wechsel zu einem
unbestätigten Code. In den 313 vorhandenen Exporten stimmten diese
Zuordnungen für alle 26 vollständigen Folgen und die vier überlappenden
Fenster mit Folgestart mit der getrennten Archivauswertung überein.
Für die vier Fenster lag jeweils dieselbe Folge ohne Vorwahlantworten vor.
Die Auswertung gibt keinen weiteren Wert zum Schalten frei.

### Zentraler Sollwert

Der Decoder erkennt in denselben Exporten sechs getrennte Empfangszeitpunkte
für `124000/0194/4`, jeweils drei bei 21,0 und 20,5 °C. Die
[HA-Simulation](../tests/test_bde_temperature_ha.py) prüft in Komfort den
Wechsel 21,0 → 20,5 → 21,0 °C, verspätete Meldungen, Gegenbedienung und
abweichende Rücklesung. Das Zahlenfeld folgt der regelmäßigen Meldung
`0227`. Weder die Quittung noch eine einzelne `0194`-Antwort ersetzt sie.
Nach einer [unlesbaren Betriebsart](../tests/test_p2_target_safety.py)
genügt die Rückkehr zu Komfort allein nicht. Erst eine neue `0227` nach
der gültigen Komfortmeldung erlaubt HA, den Sollwert zu ändern oder
als bereits erreicht zu bestätigen. Das gilt auch, wenn zwischen beiden
Betriebsartmeldungen kein Sollwert oder derselbe Sollwert eintraf.
Ist die letzte gültige Betriebsart bei der nächsten Meldung schon
30 Sekunden alt, gilt dieselbe Regel, selbst wenn der Sollwert jünger ist.
Eine solche Lücke verwirft auch die Bestätigung für den nächsten Schritt
einer Sollwertautomation. Treffen danach Komfort und derselbe Sollwert
zusammen ein, kann HA einen neuen Auftrag prüfen. Die alte Bestätigung
bleibt ungültig.
Die [Prüfung der Sollwertbestätigung](../tests/test_bde_target_feedback.py)
deckt auch den Fall ab, dass ein benötigter Wert nach 30 Sekunden verfällt
und unmittelbar darauf mit identischem Inhalt wieder eintrifft. Die
Bestätigung des vorigen Auftrags darf dann keinen Folgeschritt auslösen.
Der Eintrag im Auftragsjournal bleibt erhalten.

Der separate Messwert bleibt von der Sperre des Bedienelements unabhängig.
Raumthermostate und Zeitpläne bleiben unabhängig. Eine Bedienung über das
installierte HA mit gleichzeitigem Displayvergleich ist noch offen.

Der [Vergleich dreier Diagnosen](DIAGNOSTICS.md#sollwertwechsel-mit-drei-vorhandenen-diagnosen-prüfen)
prüft pro Richtung einen Auftrag mit einer Vorabfrage, einer Änderung
und einer Rücklesung. Das entspricht einem Zuwachs um 38 gesendete Bytes
und zwei direkten Antworten auf `0194`. Die [Tests](../tests/test_verify_bde_target.py)
verwenden den HA-Diagnoseexport. Sie prüfen auch einen fortgeschrittenen
Empfangspuffer, verspätete Sollwertmeldungen und Widersprüche trotz
gültiger Prüfsumme. Die Empfangszeiten erlauben eine Kontrolle der
Antwortfolge. Über die genaue Übergabe an den Adapter geben sie keine
Auskunft.

Die [Tests zur Bedienung am BDE](../tests/test_bde_target_override.py)
simulieren eine abweichende Rücklesung sowie einen neuen Sollwert, während
HA das Ergebnis speichert. Die Automation darf in beiden Fällen keinen
Folgeschritt auslösen. Bei einer offenen Rücklesung kann HA den aktuellen
Zustand nach drei vollständigen, übereinstimmenden Umläufen abgleichen.
Der ursprüngliche Stellversuch bleibt unbestätigt.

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

### Senden nach der Antwort auf 02D9

Am 30. Dezember 2026 erhielten zwei aus HA gesendete Einzelabfragen
zunächst keine Direktantwort. Eine identische Leseanfrage an 0196 vom
separaten WLAN-Zugang wurde vom BDE beantwortet und auch in HA empfangen.
Die Ursache im seriellen oder Netzwerkabschnitt ist damit nicht isoliert.

Im anschließenden Gerätevergleich reservierte HA das Zeitfenster weiterhin
innerhalb von 1,5 ms. Vor der Übertragung wartete HA mindestens 4 und
weniger als 6 ms. Mit dieser Pause liefen beide Abfragen direkt aus HA.

| Abfrage | Antwort an 124000 | Abstand zur Antwort auf 02D9 | Bis zur nächsten Anfrage 02DF |
| --- | --- | ---: | ---: |
| 0196, gespeicherter Zahlenwert | `0300` | 24 ms | 57 ms |
| 0195, Intensivdauer | `1e` | 24 ms | 57 ms |

Die Pause verschiebt keine Antwortfrist. Vor dem Senden prüft HA die
Verbindung, Freigabe und ausstehende Daten erneut. Ein weiteres Telegramm,
eine verspätete Ausführung oder der Verlust der Berechtigung verwirft
das reservierte Fenster. In Version 1.0 liegt der geplante Sendezeitpunkt
mit 5 ms in der Mitte des Intervalls. Bei einer Einzelabfrage kann HA
ein bereits verspätetes Fenster vor der Reservierung auslassen. Die
Gesamtfrist bleibt bestehen. Einen versendeten Befehl wiederholt HA
nicht automatisch.

### Verpasste Fenster vor der ersten Anfrage

Nach 1.0.0 plant HA das Aufwachen des Timers eine Millisekunde vor
Beginn des erlaubten Intervalls ein. Bis dahin gibt der Auftrag bei
jedem Durchlauf die Kontrolle an HA zurück. Die Prüfung unmittelbar
vor der Übergabe an den Adapter lässt weiterhin nur 4 bis unter 6 ms
nach der Reservierung zu. Die Reservierung selbst muss innerhalb von
1,5 ms erfolgen.

In einer passiven Messung entfielen von 1,534 ms bereits 1,185 ms auf
die Zeit seit der letzten Beobachtung eines leeren Eingangs. Deshalb
prüft HA bei einem aktiven Auftrag den Eingang zwischen 14 und 24 ms
nach der Anfrage 02D9 in jedem Durchlauf der Ereignisschleife. Die
Prüfung endet mit dem ersten Eingang und liest selbst keine Bytes.
Im passiven Betrieb läuft diese engere Abtastung nicht.

Solange HA noch kein Byte des Auftrags gesendet hat, darf es bei einer
Zeitüberschreitung das ungenutzte Fenster verwerfen. Nach einer Pause
über 350 ms müssen beide Zeitmessungen und die regelmäßigen Zustandswerte
neu zusammenpassen. Die Ausnahme für vollständig nachgelieferte
Messmeldungen ist unten beschrieben. Die Prüfung der Telegrammfolge läuft weiter.
Der Auftrag behält seine ursprüngliche Frist von 90 Sekunden.
`skipped_initial_slots` zählt verworfene Reservierungen seit dem Start.

Bei einer Einzelabfrage von Betriebsart, Stufe oder Intensivdauer braucht
HA nur Zeit für die Direktantwort und den Abschluss mit 02DF. Die
22 Sekunden Reserve für die Bestätigung eines Stellbefehls gelten
weiterhin für Schreibaufträge einschließlich ihrer Vorabfragen.

Am 30. Dezember maß HA vor einer Antwort auf 02D9 nur 11,9 ms.
Der Vorlauf war zu kurz, die anschließende Pause bis 02DF mit 80 ms
dagegen regulär. Im aufgezeichneten 90-Sekunden-Auftrag verhinderte
die Forderung nach drei aufeinanderfolgenden fehlerfreien Vorläufen
jede Vorabfrage. Bei der Wiedergabe passen die Vorläufe nach 19,3 und
24,2 Sekunden. Die gebündelten Telegramme nach 29,1 Sekunden bleiben
ungeeignet. Das sind mögliche Zeitfenster im Mitschnitt.

HA prüft den Vorlauf deshalb für das jeweils aktuelle Fenster. Auf
beiden Zeitachsen müssen die vier vorausgehenden Telegramme und der
Auslöser einzeln mit passenden Abständen eintreffen. Die letzten drei
abgeschlossenen Pausen zwischen 02D9 und 02DF müssen weiterhin regulär
sein. Ein Paket mit mehreren Telegrammen liefert keinen Vorlauf.
Enthält es eine der beiden Pausengrenzen, beginnt die Zählung neu.

Ab der ersten gesendeten Anfrage gelten die bisherigen Antwortfristen.
Eine fehlende Antwort, eine geänderte Bedienvorgabe oder ein
Verbindungsabbruch löst keine Wiederholung aus.

### Vorwahl über Home Assistant am 30. Dezember 2026

Am P2-Referenzgerät in Komfort blieb die Intensivlüftung ausgeschaltet.
HA änderte nur die Vorwahl. Die Antworten kamen direkt vom BDE.

| Vorgang | Vorabfrage 124000/0195 | Quittung 13C000/0195 | Rücklesung 124000/0195 |
| --- | --- | --- | --- |
| 30 auf 35 Minuten | `1e` | 11:48:56 MEZ | `23` um 11:49:01 |
| 35 auf 30 Minuten | `23` | 11:50:29 MEZ | `1e` um 11:50:34 |

Beim ersten Rückstellversuch war der Eingang bei Zustellung zuletzt vor
2,438 ms leer. HA verwarf das Fenster und sendete keinen Stellbefehl.
Eine neue Abfrage bestätigte die 35 Minuten vor der Rückstellung.

Die anschließende Korrektur für diesen Fall wurde mit einem simulierten
HA-Auftrag geprüft. Ist das lokale Zeitbudget bereits beim Einlesen des
Auslösers erschöpft, kann HA vor der Reservierung eines Stellbefehls
den nächsten Umlauf abwarten. Die direkte Vorabfrage bleibt höchstens
11 Sekunden gültig. Eine weitere Rotation muss einschließlich der
Bestätigungsreserve in die ursprünglichen Fristen passen. Ein Eingriff
am BDE beendet den Auftrag. Die zusammenhängende Vergleichsfolge für
die Wärmeelementfreigabe bleibt ausgenommen.

### Gruppierte Messmeldungen in Home Assistant

Am 30. Dezember 2026 kamen in HA auch fünf und sechs vollständige
Telegramme gemeinsam an. Die Obergrenze von vier in rc4 verwarf dadurch
korrekte Umläufe. Der allgemeine Höchstabstand beträgt 350 ms.

Bei Betriebsart und zentralem Sollwert darf innerhalb eines bereits
erkannten Umlaufs ein vollständiger Block verspätet eintreffen. Das gilt
nur nach dem Abschluss mit 02DF und vor den vier einzelnen Vorlauftelegrammen.
Die Pause muss unter einer Sekunde bleiben und spätestens 350 ms vor
dem frühestmöglichen nächsten Umlauf enden. Je angefangenem Telegrammpaar
zählen höchstens 119 ms. Beide Zeitachsen, Prüfsummen, Reihenfolge und
Zustandswerte werden weiterhin geprüft. Der Block selbst kann kein
Sendefenster liefern. Für Direktantwort, Quittung, Abschluss und das
eigentliche Senden gelten unverändert die engeren Fristen.

Für einen HA-Moduswechsel zählt die laufende Beobachtung derselben
Verbindung. Nach einem Verbindungswechsel muss die Folge aller 98
Telegramme erneut zur Referenz passen. Vor der ersten Abfrage stehen
höchstens zwei Umläufe (10,1 Sekunden) zur Verfügung. Beim zentralen
Sollwert bleiben es 63,25 Sekunden. Der Abbruchgrund
`no_window` kennzeichnet diesen Fall ohne Übertragung. Sobald die erste
Abfrage gesendet wurde, gelten die bisherigen Schrittfristen.

### Mehrere Fenster für die Betriebsart

Als Auslöser dienen ausgewählte kurze Leseantworten der Hauptplatine
(`108000 → 224000` mit 1, 2, 4 oder 8 Nutzbytes) und Quittungen regulärer
Meldungen (`118000 → 234000`). Für jedes Paar prüft HA die Adresse,
die erwartete Länge, den zeitlichen Vorlauf und die Position im bekannten
98-Telegramm-Umlauf. Auch der nächste reguläre Auftrag muss zur Hauptplatine
gehen. Schließt eine Meldung das vorherige Fenster, fließt ihr Inhalt
weiter in den Vergleich ein. Die Beobachtung im Leerlauf gibt keinen Versand frei.
Erst nach Reservierung des Auftrags prüft HA die freie Verbindung neu.
Die direkte Antwort muss einzeln in weniger als 60 ms ankommen.
Die nächste reguläre Anfrage muss an der erwarteten Position folgen,
66–350 ms nach dem Auslöser und mindestens 12 ms nach der Antwort.
TCP darf diese Anfrage zusammen mit weiteren vollständigen regulären
Telegrammen zustellen. Prüfsummen und Reihenfolge müssen stimmen.
Ein solches Paket kann kein neues Sendefenster begründen.
Das Modul 7 bleibt ausgeschlossen.

Jeder Schritt belegt ein eigenes Fenster. Ein reiner Wechsel prüft
die Betriebsart per Direktabfrage. Bei einem kombinierten Auftrag prüft
HA zusätzlich die gespeicherten Freigaben. Für die Bestätigung müssen
nach dem Stellbefehl neue Meldungen zu Betriebsart und Intensivlüftung
eintreffen. Ein gesendeter Stellbefehl wird nicht automatisch wiederholt.

### Betriebsart über Home Assistant am 30. Dezember 2026

Beim Wechsel von Komfort auf Eco Winter vergingen ab dem HA-Auftragsstatus
„Voraussetzungen werden geprüft“ 3,43 s bis zum Versandstatus und 6,41 s bis zur
zyklischen Modusmeldung. Die Antwort auf die Direktabfrage von `0191`
zeigte bereits nach 4,36 s Eco Winter. Die Abfragen von `022A`, `023F`
und `028F` lieferten vor und nach dem Wechsel jeweils `0100`.
Die einzige Schreibquittung gehörte zu `0191`.

Der erste Lauf blieb in HA unbestätigt. Auf die neue Modusmeldung folgte
ein Wechsel von `006C` von `27000000` auf `67000000`. Die Regelung fuhr
weiter auf Stufe 3 bei Anforderung 1. Für weitere Moduswechsel prüft HA
die Ventilbedingungen vor dem Schreiben. Nach dem einmaligen SET dienen
die direkten Antworten und die regulären Modus- und Intensivmeldungen
zur Bestätigung. Die Bedeutung des geänderten Ventilbits bleibt offen.

Bei der Rückstellung meldete `0191` nach 2,58 s wieder Komfort, die
zyklische Meldung folgte nach 5,54 s. Die Vorbereitung der noch
ungesendeten Leseanfrage für `022A` dauerte 1,76 ms. Das überschritt
das Zeitbudget von 1,5 ms und HA meldete den Auftrag als unbestätigt.
Auch die Vorbereitung des SET selbst verfehlte später mit 1,78 ms das
Zeitbudget. Sobald eine Reservierung vor der Übergabe an den Socket
verfällt, kann der noch ungesendete Schritt das nächste passende Fenster
derselben Transaktion nutzen. Fristen, die Bindung der ersten Rücklesung
an `0191` und das Verbot eines zweiten SET bleiben bestehen.

### Abschlussmessung über den Betriebsartwähler

Ein vollständiger Durchlauf am selben Abend über den HA-Dienst
`select.select_option`. Die Zeiten beginnen jeweils beim Absenden des
Dienstaufrufs im Heimnetz. Sie enthalten die Übertragung zu HA.

| Wechsel | Quittung | Direktantwort `0191` | Regulär `020A` | HA-Aufruf beendet |
| --- | ---: | ---: | ---: | ---: |
| Komfort → Eco Winter | 1,45 s | 1,85 s | 3,81 s | 4,24 s |
| Eco Winter → Komfort | 2,25 s | 2,35 s | 4,31 s | 4,73 s |

HA bestätigte beide Aufträge. Pro Richtung gab es einen Stellbefehl
und acht Leseabfragen. `022A`, `023F` und `028F` standen vor und nach
beiden Wechseln auf `0100`. Die Empfangsverbindung blieb bestehen.
Das ist eine einzelne Messung am Referenzgerät. Die Zeit bis zur
nächsten Bedienmöglichkeit kann länger sein. Während der Umstellung
meldete die Anlage auch die Ventilwerte `67000000` und `47000000`.
Der installierte Wähler von 1.0.1 war nach dem Hinwechsel 19,72 s
und nach der Rückstellung 19,87 s nicht verfügbar. Der separate
Betriebsartsensor zeigte dabei durchgehend die gemeldete Betriebsart.

### Direkte Anzeige am 30. Dezember 2026

Beim ersten Versuch mit direkter Anzeige hatte der HA-Wähler den
BDE-Wert Eco Winter nach 1,45 s übernommen. `020A` folgte nach 4,51 s.
Bei der Rückstellung traf die Quittung nach 0,86 s isoliert ein. Darauf
lieferte TCP die Anfrage und Antwort zu `011C` zusammen mit der Anfrage
zu `0116`. Der Auftrag blieb zunächst unbestätigt. Die reguläre Meldung
belegte Komfort nach 2,72 s und der passive Abgleich löste die Sperre.

Die Nachprüfung mit denselben Empfangsdaten erkannte den vollständigen
Block 183 ms nach dem Auslöser. Er schloss die Quittung ab. Der nächste
mögliche Kandidat folgte 316 ms später. Die Nachprüfung hat keine
Direktantwort für die damals ausgebliebene Rückfrage erzeugt.

### Abschlusslauf nach der Korrektur des TCP-Empfangs

Zeiten ab Absenden des HA-Dienstaufrufs im Heimnetz. Die Spalte
„HA-Wähler“ bezeichnet den im Recorder gespeicherten Zustandswechsel.
Die Renderzeit des Telefons ist darin nicht enthalten.

| Wechsel | Quittung | Direktantwort `0191` | HA-Wähler | Regulär `020A` | HA-Aufruf beendet |
| --- | ---: | ---: | ---: | ---: | ---: |
| Komfort → Eco Winter | 3,81 s | 3,91 s | 3,92 s | 5,16 s | 5,82 s |
| Eco Winter → Komfort | 2,32 s | 2,43 s | 2,43 s | 6,28 s | 6,72 s |

HA bestätigte beide Aufträge. Pro Richtung gab es genau einen SET und
acht GET. Die Antworten zu `022A`, `023F` und `028F` blieben jeweils
`0100`. Der Wähler wechselte ohne „Nicht verfügbar“ von Komfort zu
Eco Winter und zurück. Die Zwischenwerte von `006C` bestanden für
19,67 s bzw. 19,60 s. Die Schreibprüfung blieb aktiv. Am Ende war der
Wähler wieder bedienbar, Komfort mit Stufe 3 und 21 °C gemeldet und
die Intensivlüftung aus.

Der erste reguläre Bericht nach dem Wechsel kam in beiden Fällen
später als die Direktantwort. Der Abstand von der Direktantwort zum
Zustandswechsel im Wähler betrug nur wenige Millisekunden. Weder die
Anzeige noch der vollständige Auftrag erreichten in diesem Lauf das
Sekundenziel. Aus den einzelnen Läufen lässt sich keine generelle
Verkürzung der Auftragsdauer ableiten.

### Direktwechsel über 0191 auf der Referenz-P2 am 30.12.2026

Lokaler Patch auf 1.0.1. Beim reinen Moduswechsel über
`select.select_option` fragt HA die Betriebsart ab, schreibt sie einmal
und liest sie zurück. Der HA-Aufruf endet nach der passenden Direktantwort.
Die Auftragsbestätigung läuft mit den regulären Meldungen weiter.
Alle Zeiten gelten ab Absenden des Aufrufs im Heimnetz. Die Wählerzeit
stammt aus dem HA-Verlauf und enthält keine Darstellung auf dem Telefon.

| Wechsel | Quittung | Direktantwort | HA-Wähler | HA-Aufruf beendet | Auftrag bestätigt |
| --- | ---: | ---: | ---: | ---: | ---: |
| Komfort → Eco Winter | 0,530 s | 0,932 s | 0,936 s | 0,948 s | 2,316 s |
| Eco Winter → Komfort | 0,218 s | 0,319 s | 0,324 s | 0,329 s | 4,425 s |

Im Messpaar gab es je Richtung zwei GET und einen SET zu `0191`.
Der Wähler blieb durchgehend verfügbar. Während der Rückmeldung war
die Bedienung gesperrt. Am Ende war Komfort mit Stufe 3, 21 °C und
ausgeschalteter Intensivlüftung bestätigt und wieder bedienbar.

Vor dem Messpaar war die Anlage bereits in Eco Winter. Der nötige
Wechsel auf Komfort dauerte 4,22 s bis zum Ende des HA-Aufrufs.
Anschließend kamen reguläre Meldungen nach einer Empfangspause von
600 ms gebündelt an. Dieser Auftrag blieb unbestätigt. HA glich den
aktuellen Zustand passiv ab. Der Stellbefehl wurde nicht wiederholt.
Das Messpaar belegt daher keine garantierte Reaktionszeit unter einer
Sekunde. Ein reiner Wechsel prüft die gespeicherten Freigaben nicht.

### Historische Prüfung bis rc4

Nachprüfung am 29. Dezember 2026. Innerhalb des bestätigten Umlaufs
können zwei bis vier vollständige Telegramme zusammen eintreffen. Alle
Prüfsummen und die Reihenfolge müssen stimmen. Der Block liefert selbst
keine Zeitmessung. Vier Vorlauftelegramme, Start, Direktantwort und
Abschluss müssen einzeln eintreffen. Fragmente, größere Blöcke und
Bündel an diesen Grenzen unterbrechen die Zeitprüfung. Bei ausstehender
Antwort beendet ein Bündel den Versuch. Drei abgeschlossene Fenster, die
Prüfung beider Zeitachsen und das lokale Sendelimit bleiben erforderlich.

In zwei getrennten passiven Aufzeichnungen ergab der Vergleich vor der
Änderung jeweils null Kandidaten, danach vier und dreizehn. Die gespeicherten
Empfangszeiten erlauben keine Aussage über die verbleibende Zeit beim
tatsächlichen Senden.

In der folgenden historischen Auswertung bis einschließlich 1.0.0rc3
setzte jeder Empfangsblock mit mehreren Telegrammen oder nur einem Fragment
die Zeitprüfung für den ersten Befehl zurück. Zwischen vier passenden
`02D9`-Antworten liegen drei vollständige Umläufe mit je 98 Telegrammen.
Damit braucht die bisherige Prüfung mindestens **295 einzelne Empfänge in
Folge**. Hinzu kommen Takt, Vorlaufzeit und die vollständige Prüfsumme
jedes Telegramms.

Vor jeder Ausgabe muss HA die Verarbeitung der unmittelbar vorherigen
Anfrage in weniger als 14 ms abgeschlossen haben. Das ist der früheste
Zeitpunkt, zu dem eine passende Antwort eintreffen darf. Bei fehlender,
ungültiger oder längerer Messung bricht der Auftrag ab. Bei einem
Bedienauftrag gilt die [Grenze von 1,5 ms](#lokale-wartezeit-vor-dem-empfang)
bereits ab der letzten Beobachtung eines leeren Eingangs vor dem
Starttelegramm. Die Wartezeit bis zur Verarbeitung zählt mit.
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

### Vergleich mit der Integration 0.19.0 auf der Referenzanlage

Am 28. Dezember 2026 ließen sich 15 weitere, zeitlich getrennte Abschnitte
des Testzugangs vollständig und jeweils genau einmal in der zugehörigen
HA-Aufnahme finden. Der Vergleich beginnt und endet an gemeinsamen
Blockgrenzen. Er umfasst 131.426 identische Bytes. Weitere 434 Bytes an
den Rändern blieben auf beiden Seiten außen vor.

| Längenprüfung je Abschnitt | Testzugang | Integration 0.19.0 |
|---|---:|---:|
| Untersuchte Empfangsblöcke | 9.018 | 7.796 |
| Länge passend für ein einzelnes Telegramm | 8.968 | 7.454 |
| Längste mögliche Einzelfolge | 808 | 115 |
| Abschnitte mit mindestens 295 passenden Längen in Folge | 14 von 15 | 0 von 15 |

In 341 HA-Blöcken lag mindestens eine Blockgrenze des Testzugangs.
Bei 244 davon betrug der Abstand zum vorigen HA-Block laut
`elapsed_ms` weniger als 350 ms. Das kam in allen 15 Abschnitten vor.
Die beiden Empfänger teilen denselben Bytestrom unterschiedlich auf.
Längere Lesepausen allein erklären den Unterschied nicht. Die Aufnahmen
zeigen nicht, an welcher Stelle die Zusammenfassung erfolgt.

Die Längenprüfung liefert eine Obergrenze. Weder der Inhalt noch die
Fristen eines Stellversuchs sind damit bestätigt. Die Zeitstempel des
Testzugangs dürfen nicht als Empfangszeiten von HA dienen.

Die vollständige Zeitprüfung auf den gespeicherten Blockgrenzen ergab
13 Kandidaten in 13 Abschnitten am Testzugang. Beim HA-Empfang ergaben
sowohl die UTC-Abstände als auch die gespeicherten monotonen Abstände
null Kandidaten. In jedem der 13 Abschnitte wurden die zugehörigen
295 Telegramme bytegenau in der HA-Aufnahme gesucht. Jeweils 5 bis 20
HA-Blöcke enthielten mehrere ganze Blöcke des Testzugangs. Davon folgten
3 bis 15 mit einem Leseabstand unter 350 ms und 1 bis 5 nach einer
längeren Pause. In beiden Gruppen mussten beide Zeitangaben die jeweilige
Grenze bestätigen. Ein Kandidat am Testzugang belegt keine HA-Frist.

Bei elf der 13 Kandidaten kam das letzte Starttelegramm auch in HA
einzeln an. Für den genaueren Vergleich dienen die UTC-Abstände der
HA-Aufnahme. Pro Kandidat wurden die drei vorhergehenden Fensterabschlüsse
und die drei letzten Folgen vor dem jeweiligen Starttelegramm geprüft.
Bei neun Kandidaten fehlte mindestens eine eindeutige Blockgrenze, bei
fünf lag mindestens ein messbarer Abstand außerhalb der Vorgaben. Die
Gruppen überschneiden sich.

Bei drei Kandidaten passten alle sechs Prüfungen und alle drei
Umlaufzeiten. Trotzdem kam keine durchgehend einzeln beobachtete Folge von
295 Telegrammen zustande.

| Kandidat am Testzugang | HA-Blöcke mit mehreren Telegrammen | Telegramme darin | Leseabstände über 350 ms | Größter Leseabstand |
|---|---:|---:|---:|---:|
| 4 | 5 | 25 | 1 | 389 ms |
| 5 | 7 | 34 | 3 | 418 ms |
| 6 | 9 | 39 | 1 | 597 ms |

Alle drei Folgen waren bytegleich und vollständig. Auf jede der fünf
Pausen folgte unmittelbar ein Mehrfachblock. Der Export enthält für
dessen einzelne Telegramme keine getrennten Empfangszeiten. Eine
Auswertung allein am letzten Starttelegramm würde diese Lücken übersehen.

Mit sieben weiteren Abschnitten aus dem Parameterkatalog und der
Heizzyklusprüfung umfasste der Vergleich 22 zeitlich getrennte Abschnitte
mit 200.152 identischen Bytes. Darin sind die 15 ursprünglichen Abschnitte
enthalten. Der Testzugang erreichte 20 mögliche Zeitfenster. HA erreichte
weder nach UTC noch nach der mitgespeicherten Laufzeit ein Fenster.

In jeder dieser 20 Folgen aus je 295 Telegrammen enthielten 5 bis 20
HA-Empfangsblöcke jeweils mehrere vollständige Telegramme. Bei einer Folge
mit fünf solchen Blöcken lag sogar der größte Leseabstand unter 310 ms
auf beiden Zeitachsen. Die Grenze von 350 ms allein erklärt die fehlenden
Fenster also nicht. Die Zeitvorgaben bleiben unverändert.

Bei 19 dieser 20 Folgen lagen insgesamt 48 Pausen über 350 ms mit
beiden angrenzenden HA-Blöcken vollständig innerhalb der Folge. Beide
HA-Zeitangaben bestätigen jede Pause. Die UTC-Abstände lagen zwischen
351 und 2.105 ms, der Median bei 424 ms. Bei 47 Pausen kam anschließend
ein Mehrfachblock. An den gleichen Bytegrenzen betrug der größte
Abstand zwischen zwei Einzeltelegrammen am Testzugang rund 100 ms.
Der Vergleich verwendet dieselben 22 Abschnitte. Ob während der Pausen
schon Daten am HA-Rechner lesbar waren, ist darin nicht aufgezeichnet.

Für die zwei Verbindungen liegen insgesamt 56 überlappende HA-Exporte vor.
Jeweils nur der letzte Zählerstand ging in den Vergleich ein. Der
Auswertungszeitraum ist länger als die 15 direkten Vergleichsabschnitte.

| Messung | Erste Verbindung | Zweite Verbindung |
|---|---:|---:|
| Gelesene Blöcke mit genau einer TCP-Übergabe | 1.241.135 | 20.585 |
| Gelesene Blöcke ohne eindeutige Übergabe | 0 | 0 |
| Blöcke mit mehreren vollständigen Telegrammen | 31.855 | 1.089 |
| Davon nach mehr als 350 ms | 4.831 | 296 |
| Davon mit mindestens 14 ms vorheriger Verarbeitung | 759 | 91 |

Damit waren alle 32.944 Mehrfachblöcke schon beim Aufruf von
`ReceiptReader.feed_data` zusammen. Für jeden war die vorherige
Verarbeitung gemessen. Zieht man beide möglichen Verzögerungen vollständig
ab, bleiben **mindestens 26.967** Blöcke mit höchstens 350 ms Leseabstand
und weniger als 14 ms vorheriger Verarbeitung. Beide Gruppen können sich
überschneiden. Über die Ursache vor der TCP-Übergabe geben die Zähler
keinen Aufschluss.

### Leseabstände vor und nach einem Mehrfachblock

Für den Vergleich dienen je drei aufeinanderfolgende HA-Blöcke im
bytegleichen Ausschnitt. Die äußeren beiden enthalten je ein Telegramm.
Am Testzugang kam jedes beteiligte Telegramm einzeln an. Gemessen wird
jeweils vom letzten Byte eines Blocks bis zum letzten Byte des nächsten
Blocks. Von beiden HA-Abständen ziehen wir die zugehörigen Abstände am
Testzugang ab. Dafür müssen die Uhren der Empfänger nicht synchron laufen.

| HA-Aufnahmen | Median bis zum Bündel | Median bis zum nächsten Block | Median der Summe je Folge | Erst über 10 ms länger, dann über 10 ms kürzer | Vergleich mit drei Einzelblöcken |
|---|---:|---:|---:|---:|---:|
| 15 neuere Abschnitte | +20,51 ms | −20,04 ms | +0,05 ms | 132 von 210 | 201 von 6.736 |
| 35 frühere Abschnitte | +17,94 ms | −17,30 ms | +0,26 ms | 836 von 1.560 | 1.375 von 35.750 |

Die Tabelle verwendet die UTC-Abstände. Mit den gerundeten monotonen
Abständen zeigen 133 der 210 neueren Folgen dasselbe Muster. Für die
älteren Aufnahmen ergeben sich je nach Rundung 831 oder 835 Treffer.
Die 10 ms dienen ausschließlich dem Vergleich. Die Folgen können sich
überschneiden. Der Abstand bis zum nächsten Block gleicht die Verzögerung
häufig wieder aus. Wo die Verzögerung entstand, lässt sich daraus
allein nicht ablesen.

Gerade bei kurzen Abständen lohnt sich der Blick auf den Vorgänger.
Bei 38 der 57 neueren Fälle unter 100 ms laut `elapsed_ms` enthielt
schon der vorherige HA-Block mehrere Telegramme. In 21 Fällen folgte
der Vorgänger auf eine Pause über 350 ms. Die Gruppen können sich
überschneiden. Für zwei Fälle lag der Vorgänger außerhalb des
bytegleichen Ausschnitts. Unter den 15 kurzen Fällen, die alle Kriterien
der Tabelle erfüllen, zeigte keiner das dort gezählte Muster.

Bei der privaten Wiedergabe der 55.151 HA-Blöcke aus den 50
Ausschnitten ließen sich 4.285 Pausen oder
Mehrfachblöcke mit ihren Nachbarn abgleichen. In zehn Fällen endete
der Ausschnitt unmittelbar nach dem Ereignis. Die nächsten Werte blieben
leer. Die Zeitprüfung ergab weiterhin null Kandidaten. Aus alten
Lesezeitpunkten werden keine Timeraufrufe rekonstruiert.

### Einfluss der Blockgrenzen im lokalen Versuch

Im ersten Vergleich haben wir pro Versuch genau zwei am Testzugang
einzeln aufgezeichnete Telegramme zusammengefasst. Das jeweilige Paar
kam in HA tatsächlich als ein Block an. Es lag abseits des Starts, des
Vorlaufs und des Abschlusses. Der gemeinsame Block erhielt für die
Simulation den Zeitpunkt des zweiten Telegramms am Testzugang. Die
übrigen Zeiten und alle Bytes blieben gleich. Für die 13 Zeitfenster
ergaben sich so 51 Varianten. Der Leseabstand vor dem zusammengefassten
Block betrug 80 bis 112 ms. Keine Variante erzeugte eine zusätzliche
Pause über 350 ms. Alle 51 verloren das jeweils vorher erkannte
Zeitfenster.

Für den zweiten Vergleich hat eine lokale Gegenstelle die Ausschnitte
4 bis 6 mit je 341 Telegrammen einschließlich Vorlauf an ein isoliertes
Home Assistant 2026.12.0 übergeben. Die Zeitabstände wurden in Echtzeit
nachgestellt. Das Betriebssystem konnte die tatsächliche Ausführung
verschieben.

| Blockgrenzen | Vorgesehene Zeiten | Zeitlich passende Ausschnitte |
|---|---|---:|
| Einzelne Telegramme | Testzugang | 2 von 3 |
| Wie in HA | Letztes Telegramm des Blocks am Testzugang | 0 von 3 |
| Wie in HA | Aufgezeichnete HA-Lesezeiten | 0 von 3 |

Alle neun Durchläufe behielten die vorgegebenen Blockgrenzen und die
44.118 Bytes bei. Beim dritten einzeln gesendeten Ausschnitt blieb
das Fenster trotz vollständiger Einzelempfänge aus. Die Gegenstelle
verfehlte in diesem Lauf ihren Zeitplan um bis zu 7,44 ms. Welcher
Abstand die Prüfung scheitern ließ, wurde in dem Lauf nicht erfasst.
Die beiden Treffer belegen nur ein mögliches Zeitfenster im Simulator.
Die Bedienrechte waren deaktiviert. HA hat keine Nutzdaten gesendet.

Ein eigener Durchlauf mit Ausschnitt 6 variierte nur den geplanten
Zeitpunkt des letzten Starttelegramms. Bei allen 341 Einzelübergaben
pro Versuch lief die lokale Ereignisaufnahme mit. Sie zeigte für den
Abstand zur letzten Anfrage 18,97 → 27,24 → 18,88 ms. HA erkannte im
ersten und dritten Versuch ein Zeitfenster. Im mittleren Versuch
überschritt der letzte Abstand die zulässigen 14 bis 24 ms.
Der Vergleich belegt die Wirkung dieser gezielten Verzögerung.
Der Grund für den ausgebliebenen Treffer im vorigen Lauf bleibt offen.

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

### Kurze Verzögerungen in Home Assistant

Die [Empfangsdiagnose](DIAGNOSTICS.md#eine-einzelne-lesepause-untersuchen)
wertet auch kurze Abstände zwischen Lesevorgängen mit dem bereits laufenden
100-ms-Timer aus. Sie zählt die Übergaben pro Mehrfachblock über die
gesamte Verbindung. Ein neuer Zeitabschnitt beginnt ohne vorherigen
Timerwert. Die Fristen und die Prüfung einzelner Telegramme bleiben gleich.

Ein lokales Gegenstück lieferte einem isolierten Home Assistant 2026.12.0
jeweils eine Markierung und zwei Telegramme. Im ersten Fall lieferte es
beide gemeinsam nach einer Pause. In den übrigen Fällen übergab es sie
getrennt im Abstand von 80 bis 86 ms. Bei jedem Durchlauf wurde nur eine
Stelle gezielt um 222 ms verzögert. Die Tabelle zeigt den gerundeten Median
aus je drei Läufen in Millisekunden. Alle 456 Bytes kamen in der richtigen
Reihenfolge an. Die P2-Bedienrechte waren aus, HA sendete null Nutzdatenbytes.

| Verzögerung | Leseabstand | Übergaben | Wartezeit ab erster Übergabe | Timerabstand | Vorherige Verarbeitung |
|---|---:|---:|---:|---:|---:|
| Quelle | 223 | 1 | < 1 | 101 | < 1 |
| Ereignisschleife von HA | 225 | 1 | < 1 | 225 | < 1 |
| Nächster Leseaufruf | 223 | 2 | 183 | 101 | < 1 |
| Synchroner HA-Empfänger | 228 | 1 | < 1 | 228 | 227 |

Ein gemeinsamer Empfang allein unterscheidet die Quelle nicht von einer
blockierten Ereignisschleife. Selbst eine kurze Verarbeitung des letzten
Blocks schließt eine spätere Verzögerung der Ereignisschleife nicht aus.
Die Zeitwerte sind Beobachtungen aus diesem lokalen Versuch. Die
Zeitprüfung der Bedienung verwendet weiterhin nur isolierte Telegramme.

Bei weiteren zwölf lokalen Versuchen mit 65 ms Verzögerung blieben
sämtliche gemessenen Timerabstände unter 100 ms. Auch hier waren beim
verzögerten Lesen zwei Übergaben erkennbar. Ein Timerabstand unter
100 ms schließt einen kurzzeitig blockierten HA-Ablauf nicht aus.
Beim [Vergleich der 15 Mitschnitte](#vergleich-mit-der-integration-0190-auf-der-referenzanlage)
lagen 57 der 341 Leseabstände vor einem zusammengefassten Block unter
100 ms. Ohne weitere Beobachtungen bleibt deren Ursache offen.

Die [ergänzte Diagnose](DIAGNOSTICS.md#eine-einzelne-lesepause-untersuchen)
zeigt die Verspätung desselben Timers auch über Lesegrenzen hinweg.
In einem weiteren Versuch mit 65 ms Verzögerung lieferten vier Varianten
bei zwei Startzeitpunkten und je fünf Wiederholungen insgesamt 40
Beobachtungen. War der Timer nach rund 30 ms fällig, lag die gemessene
Verspätung bei blockierter HA-Ereignisschleife oder synchronem Empfänger
zwischen 31 und 39 ms. Bei gemeinsamer Lieferung durch die Quelle oder
verzögertem Leseaufruf blieb sie unter 1 ms. War der Aufruf erst nach
rund 90 ms fällig, blieb das Feld in allen 20 Fällen leer. HA übernahm
alle 1.520 Bytes in Reihenfolge und sendete null Nutzdatenbytes. Es
läuft weiterhin nur der vorhandene Timer.

[HA-Empfangstests](../tests/test_p2_batch_timing_ha.py) ·
[Timergrenzen und Neustart der Messreihe](../tests/test_bde_read_boundaries.py)

In zwölf weiteren lokalen Vergleichen mit Home Assistant 2026.12.0
erhielt die Integration alle 492 simulierten Bytes und sendete keine
Nutzdaten. Bei sechs gezielt verzögerten Lesevorgängen lagen die
TCP-Übergaben rund 453 bis 455 ms und die Auswertungsstarts nur rund
285 bis 290 ms auseinander. Alle sechs Fälle erschienen in
`recent.delivery_only_gaps`. Drei enthielten zugleich mehrere Telegramme.
Drei Pausen über 350 ms auf beiden Zeitachsen erschienen nur in
`recent.gaps`. Drei kurze Vergleichsabstände erschienen in keiner der
Pausenlisten. Der Versuch prüft die Unterscheidung im Empfänger.
Für die früheren Aufnahmen
fehlen die nötigen Übergabezeiten.

### Lesebereitschaft vor der TCP-Übergabe

Im lokalen Home Assistant 2026.12.0 verglich die
[optionale Beobachtung](DIAGNOSTICS.md#empfangszeiten-der-p2)
in 15 Sekunden 96 Blöcke. Von 48 Mehrfachblöcken kamen 36 aus einer
einzigen Übergabe. In 24 Fällen war die Verbindung mindestens 14 ms vor
der Übergabe lesbar. Der Empfänger zeichnete alle 1.824 Bytes in
Reihenfolge auf und sendete keine Nutzdaten.

Zwei getrennte Kontrollläufe prüften die Zuordnung. Wenn der Simulator
die HA-Ereignisschleife oder die Verarbeitung des vorigen Blocks
verzögerte, erreichten 24 von 24 Mehrfachblöcken die 14-ms-Grenze.
Im zweiten Lauf erreichte keiner von 24 Blöcken diese Grenze. Dort
übergab die Quelle zwölfmal beide Telegramme gemeinsam, zwölfmal
verzögerte sich erst das Lesen nach getrennter Übergabe. Die Zähler
können die Ursache eines einzelnen Falls im Betrieb nicht bestimmen.
Der [Vergleich](../tests/test_p2_socket_readiness.py)
ersetzt keine Messung am installierten HA-System.

### Lange Pausen zwischen zwei TCP-Übergaben

Für den [optionalen Kurzvergleich](DIAGNOSTICS.md#empfangszeiten-der-p2) erhielt
Home Assistant 2026.12.0 lokal dreimal dieselbe simulierte Folge mit
je 392 Telegrammen und 5.720 Bytes. Der Empfänger sendete dabei keine
Nutzdaten. In den jeweils 15 Sekunden Beobachtungszeit ergab sich
folgendes Bild.

| Eingefügte Verzögerung | Pausen über 350 ms | Innerhalb von 350 ms lesbar | Erst später beobachtet |
|---|---:|---:|---:|
| Keine | 0 | 0 | 0 |
| Dreimal 450 ms in der HA-Ereignisschleife | 3 | 3 | 0 |
| Dreimal 450 ms an der Quelle | 3 | 0 | 3 |

Bei der längsten Pause der HA-Ereignisschleife war die Verbindung
nach 84 ms lesbar. Bis zur Übergabe vergingen weitere 409 ms.
Bei der längsten Pause der Quelle lagen zwischen Beobachtung und
Übergabe unter 1 ms. Ein verspätet ausgeführter Beobachter könnte
ebenfalls erst kurz vor der Übergabe aufwachen. Die Messung ändert
weder die Zeitgrenzen noch die Zulassung eines Auftrags.

### Zustandsmeldungen bei der Verarbeitung von Empfangsblöcken

Bei den beiden optionalen [Lüfterprozentwerten](../tests/test_fan_percentage_updates.py)
reicht eine Aktualisierung je Empfangsblock mit Stellwert oder zugehöriger
Kennlinie sowie bei Ablauf und Verbindungswechsel. In 15 Mitschnitten mit
9.042 Blöcken sank die Zahl ihrer gemeinsamen HA-Zustandsmeldungen von
7.782 auf 372. Nach jedem Block stimmten Zustand, Verfügbarkeit und
Attribute überein. `last_reported` der beiden Sensoren wird bei
unbeteiligten Empfangsblöcken nicht mehr fortgeschrieben. Prozessorlast
und Anzahl nutzbarer Schaltfenster im Betrieb bleiben zu prüfen.

Für [sieben BDE-Anzeigen und zwei Kalenderwerte](../tests/test_p2_panel_updates.py)
wurden dieselben 9.042 Blöcke mit und ohne die vier Bedienrechte
abgespielt. Beim Vergleich mit einer Aktualisierung nach jedem gemeldeten
Block sank die Zahl der Aufrufe für diese neun Entitäten je Durchlauf
von 35.019 auf 6.556. Zustände und Attribute stimmten nach jedem Block
überein, auch bei den vier zusätzlich geprüften Bedienelementen.
Das misst Aufrufe in der Simulation. Wie viel Zeit der installierte
Empfänger dadurch gewinnt, ist offen.

Für die [vier P2-Bedienelemente](../tests/test_p2_control_updates.py)
wurden auf beiden Empfangswegen dieselben 22 Archivabschnitte abgespielt,
insgesamt 200.152 Bytes je Weg. Alle vier Rechte waren im Test aktiv. Die Reihenfolge
und die Blockgrenzen innerhalb jedes Abschnitts blieben erhalten.

| Empfangsweg | Blöcke | Aufrufe vorher | Aufrufe mit gezielter Aktualisierung |
|---|---:|---:|---:|
| Home Assistant | 11.923 | 21.436 | 3.980 |
| Testzugang | 13.685 | 23.664 | 4.209 |

Nach jedem Block stimmten Zustände und Attribute mit dem vorherigen Stand
überein. Das Archiv enthält hier keine verfügbare Eco-Auswahl. Separate
Tests prüfen den Wechsel nach Eco, die gespeicherte Stufe und deren Ablauf.
Die Prüfung der Bedienrechte bleibt für jeden Auftrag unabhängig von der
Anzeige. Bei unbeteiligten Meldungen wird `last_reported` der Bedienelemente
seltener aktualisiert. Der Vergleich misst weder Zeitgewinn im Betrieb noch
die Zahl sicherer Schaltfenster.

Ein Block kann eine ungültige Antwort und anschließend einen gültigen,
unabhängigen Messwert enthalten. Deshalb zählen alle erkannten Quellen
des Blocks. Beim Ablauf eines Werts, bei Verbindungswechsel und bei
geänderter Konfiguration aktualisiert die Integration die betroffenen
Anzeigen weiterhin. Für diese Anzeigen ist `last_reported` kein
Zeitstempel des letzten beliebigen Telegramms.

### Getrennte Empfangsprüfung im Simulator

Bei 18 der 20 Kandidaten am Testzugang las HA das auslösende Telegramm
einzeln. In 16 Fällen kamen auch die letzten fünf Telegramme einzeln an.
Bei 15 davon passten alle vier Abstände sowohl nach Empfangszeit als auch
nach verstrichener Zeit. Betrachtet man die gesamte Folge von 295 Telegrammen,
zeigen 19 der 20 Ausschnitte auf beiden Zeitachsen eine Lesepause über
350 ms. Das gilt auch ohne Leseblöcke, die über eine Abschnittsgrenze
reichen. Im übrigen Ausschnitt kamen fünf Blöcke gebündelt an. Ein sauberer
Schluss allein genügt daher nicht.

Im lokalen Versuch lasen HA und ein separater Empfänger dieselbe Folge
über zwei lokale TCP-Verbindungen. Ein dritter Vergleich wertete die
weitergereichten Daten des separaten Empfängers in der HA-Ereignisschleife
aus. Die Empfangszeit blieb dabei erhalten. Die Zeitabstände waren simuliert.
Bei 342 Telegrammen ohne Pause erkannten alle drei Auswertungen ein Fenster.
Bei einer früheren Pause von 65, 222 oder 600 ms in HA erkannte jeweils
nur der separate Empfänger das Fenster. Dasselbe geschah bei 65 ms Pause
direkt am Auslöser. Waren bereits an der Quelle zwei Telegramme gebündelt,
erkannte keine Auswertung ein Fenster.

Der längere Versuch nutzte je 686 Telegramme und simulierte Ausgangswerte.
Die Zahlen geben die längste zusammenhängende Folge passender abgeschlossener
Fenster für die jeweilige Schaltrichtung an.

| Ausgangslage | HA | Separater Empfänger | Weiterverarbeitung in HA |
|---|---:|---:|---:|
| Aus, 600 ms Pause vor dem ersten Fenster | 0 | 4 | 0 |
| Ein, 222 ms Pause vor dem ersten Fenster | 0 | 4 | 0 |
| Aus, 65 ms Pause am ersten Auslöser | 0 | 4 | 0 |
| Ein, an der Quelle gebündelt | 0 | 0 | 0 |

Beim ersten Auslöser während der 65-ms-Pause hatte HA noch zwölf Bytes
zu verarbeiten. Eine getrennte Zeitprüfung kann somit ein Fenster erkennen,
während eine Gegenbedienung noch ungeprüft ist. Vor einer Nutzung müsste
auch der aktuelle HA-Zustand für genau diesen Auftrag rechtzeitig bestätigt
sein. Alle Versuche blieben empfangsseitig. Die Integration übernimmt aus
diesem Versuch weder eine Sendefreigabe noch geänderte Zeitgrenzen.

### Übergabe zwischen Empfänger und HA

Im [Offline-Modell](../tools/p2_handoff.py) prüft der Empfänger jeden
Block mit der regulären Transaktionslogik. Das Modell speichert nur den
Namen eines möglichen Schritts. Es hat keinen Anschluss und gibt keine
Befehlsbytes zurück. Die Integration verwendet es nicht zum Schalten.

HA quittiert die Blöcke in Empfangsreihenfolge nach der Auswertung und
den synchronen Aktualisierungen. Für jedes Fenster muss der unmittelbar
vorherige Block vor dem Auslöser und in weniger als 14 ms vollständig
verarbeitet sein. Der Auslöser selbst braucht eine eigene Bestätigung.
Im aktuellen Modell gilt die Frist von 1,5 ms ab der letzten Beobachtung
eines leeren Eingangs bis zur endgültigen Freigabe im Empfänger. Die
Prüfung gehört zur einzelnen Vorgängeranfrage dieser Verbindung und
dieses Auftrags. Sie beginnt frühestens nach 14 ms und gilt nur für den
nächsten Block. Auch die mögliche Wartezeit bis zur TCP-Übergabe zählt
für die Höchstfristen von Antwort und Folgeanfrage. Ein Timer prüft die
aktuelle Frist erneut, wenn eine Antwort oder die reguläre Folge
ausbleibt. Ein früherer Termin darf eine inzwischen beantwortete Anfrage
nicht abbrechen.

Die [Gegenproben](../tests/test_p2_handoff.py)
prüfen für jeden der vier Schritte verspätete, fehlende und vertauschte
Bestätigungen, einen Widerruf sowie einen weiteren Empfang. Eine neue
Meldung vor der Verarbeitung des letzten Echos verhindert auch den
vorzeitigen Abschluss.

Für den Archivvergleich begann die simulierte Transaktion jeweils am
Anfang eines der **22 gemeinsamen Abschnitte**. Von den 20 zeitlich
passenden Folgen am Testzugang erlaubten fünf den ersten Schritt zum
Einschalten, die Vorablesung der Dauer. In den übrigen 15 lief der
Verdichter. Die erste Abweichung war zehnmal die Drehzahl, viermal das
Ventilwort und einmal die Betriebsart. Zum Ausschalten passte keine Folge.
Mit den originalen HA-Blöcken ergab sich auf beiden Zeitachsen kein
erster Schritt. Angenommene lokale Verarbeitungszeiten von 0, 1 und
1,499 ms lieferten dieselben Ergebnisse. Bei genau 1,5 ms blieb auch
am Testzugang kein Schritt übrig. Es wurden keine Antworten ergänzt.
Diese frühere Rechnung prüft den ersten Schritt innerhalb der 22
Abschnitte ab dem Empfangszeitpunkt. Für die strengere Prüfung fehlt
im Archiv der Zeitpunkt der letzten Beobachtung des leeren Eingangs.
Die [größere Auswertung](#zeitfenster-und-anlagenzustand) zählt
einzelne Fenster aus einem anderen Umfang.

In einer temporären HA-Instanz mit simuliertem Gegenstück blieben
Vorwahl, Ausgangswert, Stellschritt und Rücklesung beim Ein- und
Ausschalten im Zeitrahmen. Die früheren Pausen der HA-Ereignisschleife
von rund 600 bzw. 222 ms waren vor dem ersten Fenster aufgeholt.
In zwei weiteren Läufen kam die Antwort von HA bereits bei der
Vorablesung zu spät. Beide brachen vor dem ersten simulierten Schritt
ab. Eine getrennte Verarbeitung garantiert somit kein passendes Fenster.
Ein Entzug des Bedienrechts unmittelbar vor dem Stellschritt brach
die Folge ab, auch wenn das Recht sofort zurückkam. Das Testprogramm
ersetzte den Sendeweg und spielte die Antworten vorab festgelegt ein.
Die HA-Aufträge endeten im lokalen Journal mit `aborted`. Es gibt
keinen Nachweis einer Gerätewirkung oder einer rechtzeitigen tatsächlichen
Übertragung.

### Abbruch an der Übergabe des Stellbefehls

Im [getrennten Empfängermodell](../tools/p2_handoff.py) zählt erst die
letzte Freigabe des Empfängers als simulierter Stellversuch. Ein vorbereiteter
Befehl reicht dafür nicht aus. Freigabe und Abbruch verwenden dieselbe
Sperre. Die [Tests mit dem Auftragsjournal](../tests/test_p2_handoff.py)
prüfen für Ein und Aus jeweils acht Abbruchzeitpunkte und Bedingungen.
Der Empfänger erzeugt dabei keine Ausgabe. Nur der Prüfstand speichert das
Ergebnis außerhalb des Zeitfensters in einem temporären Verzeichnis.

| Zeitpunkt | Ergebnis bei geordnetem Abbruch |
|---|---|
| Vor der letzten Freigabe oder bei belegtem Anschluss | Abgebrochen, kein Stellversuch |
| Ab der Freigabe bis zur vollständigen Prüfung | Unbestätigt, Bedienung gesperrt |
| Nach rechtzeitiger Quittung, Rücklesung und verarbeiteter Reglerantwort | Bestätigung bleibt erhalten |

Die [HA-Diensttests](../tests/test_bde_dispatch_cancellation.py) prüfen
den aktuellen Bedienweg getrennt. Auch ein zweiter Abbruch während der
Speicherung darf die rechtzeitig festgestellte Bestätigung nicht löschen.
Der abgebrochene Aufruf berechtigt nie zu einem Folgeschritt. Eine
Restzeitschätzung braucht zusätzlich denselben Empfang und eine erfolgreich
gespeicherte Bestätigung. Bei hartem Prozessende vor Abschluss bleibt
hingegen nur die [offene Reservierung](#neustart-nach-fehlender-quittung).
Die getrennte Verarbeitung ist weiterhin ein Offline-Modell.

### Verbindungswechsel während eines Auftrags

Im HA-Empfänger zieht ein [Verbindungsende](../tests/test_bde_disconnect.py)
die Messwerte, BDE-Antworten und die Anzeige „bereits eingestellt“ sofort
zurück. Auch wenn der Anschluss längere Zeit zum Schließen braucht, bleiben
alte Werte nicht als aktuell sichtbar. Die laufende Aufnahme endet mit
`disconnected` und behält die bis dahin empfangenen Bytes. Nach dem
Wiederverbinden benötigt jede Anzeige wieder frische Meldungen.

Direkt nach dem Speichern der Reservierung prüft HA erneut den Empfang.
Warten inzwischen Daten in der Leseschlange oder am Anschluss, ist ein
Telegramm noch unvollständig oder steht die Verbindung vor dem Ende,
bricht der Auftrag vor der ersten Abfrage ab. Der
[Test mit lokalen Anschlüssen](../tests/test_bde_recovery_socket.py)
prüft auch den späteren Abgleich eines offenen Auftrags. Vor der Freigabe
muss der Anschluss ruhig sein. Wartende Daten bleiben für den normalen
Empfang erhalten. Nach einem Widerspruch genügt es bei Eco nicht, nur
erneut die passende Stufenanforderung zu sehen.

Im [getrennten Offline-Modell](../tools/p2_handoff.py) gehört jeder Block
zu einem Empfang und erhält beim Eingang eine laufende Nummer. Der Aufruf
zur Bestätigung bleibt an die damalige Auftragskennung und den damaligen
Versuch gebunden. Nach einem Wechsel verwirft der neue Empfänger alte
Blöcke vor der Dekodierung. Bleibt die Verbindung bestehen, gelangen die
Messwerte weiterhin zu HA. Ein neuer Versuch benötigt eigene Zeitnachweise
nach der Reservierung. Seine ursprüngliche Gesamtfrist bleibt erhalten.
Die [Tests für beide Schaltrichtungen](../tests/test_p2_handoff.py)
unterbrechen vor der Verarbeitung, vor der abschließenden Freigabe und
nach dem simulierten Stellschritt. Im letzten Fall sperrt das Journal auch
nach einem Verbindungswechsel den nächsten Auftrag.

Für den Dienstabbruch spielt die Reihenfolge innerhalb einer einzigen
HA-Schleife eine Rolle. Im Modell beendet der Abbruch der wartenden
Aufgabe den zugehörigen Versuch synchron. Ein erst bei der nächsten
Gelegenheit ausgeführter Rückruf käme unter Umständen nach dem
Stellschritt. Vier zusätzliche Diensttests erreichen mit kontrollierter
Zeit gezielt diesen Punkt. Sowohl beim Abbruch als auch beim Entzug und
sofortigen Wiedererteilen des Rechts entfällt der Stellschritt für Ein
und Aus. Der Prüfstand ersetzt dafür das Warteobjekt des HA-Dienstes.
Die Integration selbst verwendet weiterhin ihren bisherigen Empfänger.

Bei der Wiedergabe in einer temporären HA-Instanz mit zwei getrennten
Ereignisschleifen und simulierten Telegrammabständen gelang der vollständige
Abgleich für beide Richtungen in verschiedenen Durchläufen. Die Zeitvorgabe
wurde jedoch wiederholt verfehlt. Bei einem Ausschaltversuch ohne absichtliche
Pause entfielen vom Eingang bis zur letzten Prüfung rund 0,41 ms auf die
Übergabe an HA und 0,70 ms auf die Verarbeitung dort. Zusammen mit den
übrigen Schritten verstrichen 1,59 ms. Der Empfänger lehnte den Stellschritt
ab. Versuche, die schon vor dem geplanten Eingriff abbrechen, zählen nicht
als Nachweis dieses Eingriffs. Die Messung belegt weder die Ursache der
Pausen am installierten HA noch einen zuverlässig nutzbaren Sendeweg.

### Lokale Wartezeit vor dem Empfang

Wenn HA kurz blockiert ist, können Daten bereits am Anschluss warten,
bevor der Empfänger ihnen eine Uhrzeit zuordnet. In einer lokalen Simulation
vergingen nach dem Absenden des Starttelegramms rund 4,45 ms bis zur
ersten simulierten Abfrage. Ab der Übergabe an HA waren es nur 0,39 ms.
Der bisherige Empfänger hätte dieses Fenster genutzt.

Die Integration verwendet ab 0.19.1 für die [Abbruchdiagnose](DIAGNOSTICS.md#offene-p2-aufträge-ab-019)
die letzte Zeitmessung des abgelehnten Schritts. Die [Tests](../tests/test_bde_handoff_budget.py)
trennen die lokale Zeitgrenze, zu alte Vorabfragen und die verbleibende
Bestätigungszeit. Ein früheres `time_budget` allein belegt keine dieser
Ursachen im Einzelnen.

Im lokalen Versuch mit HA 2026.12.0 bestätigte der Simulator zunächst Ein.
Beim anschließenden Aus verzögerte eine absichtliche Pause die Verarbeitung
vor der zweiten Vorabfrage. Von insgesamt 4,89 ms entfielen 4,56 ms auf die
Zeit bis zur Übergabe an HA. Die Vorabfrage und der Ausschaltbefehl
entfielen. Der simulierte Zustand blieb Ein. HA gab den Hinweis zur
Prüfung am BDE aus. Die Messung betrifft nur diesen simulierten Versuch.

Die Integration prüft deshalb bei einem laufenden Auftrag nach der
einzeln empfangenen regulären Anfrage zu `02D9` kurz den Eingang.
Ab 14 ms nach der Anfrage und längstens bis 24 ms danach prüft sie
in Abständen von mindestens 0,5 ms, ob Decoder, Lesepuffer und Socket
leer sind. Sie liest dabei keine Bytes aus dem Socket. Eine Verzögerung
der Prüfung verkürzt die verbleibende Zeit. Es gibt keine zusätzliche
Anfrage und keine dauernde Abtastung im passiven Betrieb.

Nur der unmittelbar folgende Block am selben Anschluss kann den
Zeitpunkt der letzten erfolgreichen Prüfung verwenden. Er muss spätestens
beim Empfang des Blocks liegen. Bis zur endgültigen Entscheidung müssen
weniger als 1,5 ms vergangen sein. Die Integration berechnet unveränderliche
Telegramme vorab. Berechtigung und Anlagenzustand prüft sie weiterhin
an den aktuellen Daten. Die letzte Zeitmessung erfolgt nach der Berechnung
der verbleibenden Fristen, auch im getrennten Empfangsmodell.

Im [Test mit kontrollierter Uhr](../tests/test_bde_local_delay.py)
blieb ein Stellversuch nach 1,499 ms möglich. Ab 1,5 ms und ohne
gültige Prüfung entfiel er. Scheitert erst die Rücklesung, bleibt die
Wirkung des Stellversuchs offen und ein Folgeauftrag gesperrt.

Ein vorzeitig geweckter Timer liefert vor 14 ms keinen gültigen Beleg.
So kann ein schon vor der Mindestzeit eingetroffenes Telegramm nicht
durch spätere Verarbeitung zulässig werden. Auch bei einer passenden
Übergabe zählt die Zeit seit der letzten Prüfung mit leerem Eingang.
Die Obergrenzen für Antwort und Folgeanfrage verkürzen sich jeweils
um den Abstand dieser Prüfung zum Empfang. Mindestabstände und das
Zeitfenster für den Versand bleiben unverändert.

In einer temporären HA-Instanz mit identischer Telegrammfolge und
simulierten Abständen erreichte der geänderte Empfänger im ungestörten
Lauf alle vier Schritte. Bei der Pause vor dem Starttelegramm lag
die letzte Beobachtung des leeren Eingangs schon beim Empfang 6,79 ms
zurück. Die erste Abfrage entfiel. Das getrennte Modell verwarf diesen
Fall ebenfalls. Es verfehlte in einem Lauf auch ohne geplante Pause
die Frist. Die Läufe zeigen einzelne Abläufe. Sie belegen weder eine
Erfolgsquote noch die Zeit auf dem Bus oder die Eignung des installierten HA.

### Vier Schritte unter Last

In einer temporären Instanz von HA 2026.12.0 liefen je vier Versuche
pro Situation und Empfangsweg, jeweils zweimal Ein und zweimal Aus.
Die Vergleichsreihe vor und nach der Anpassung umfasst 64 Läufe.
Jeder Lauf erhielt sieben Umläufe mit 10.053 Bytes. Der Inhalt war je
Richtung identisch. Die Zeitabstände und Antworten waren simuliert.
Um die Eingaben vergleichbar zu halten, spielte die Simulation alle
Antworten auch nach einer ausgelassenen Anfrage ein.
Das getrennte Modell maß hier noch ab der TCP-Übergabe. Der direkte
Empfänger berücksichtigte bereits die letzte Beobachtung des leeren
Eingangs. Die strengere Prüfung im getrennten Modell folgte erst in der
anschließenden Vergleichsreihe.
Die direkte Variante nutzte die HA-Auftragslogik mit einer Ausgabe in
den Arbeitsspeicher. Beim getrennten Empfang zählt nur die Entscheidung
des Offline-Modells. Es gab keine Verbindung zur Anlage.

| Lage der Pause | Alle vier Schritte direkt, vorher → nachher | Alle vier Schritte im getrennten Modell, vorher → nachher |
|---|---:|---:|
| Ohne eingefügte Pause | 4 → 4 | 3 → 3 |
| Frühe Pause von rund 225 ms, Ende über 800 ms vor dem Starttelegramm | 0 → 0 | 3 → 0 |
| 6 bis 8 ms über dem Starttelegramm für den Stellbefehl | 0 → 0 | 0 → 0 |
| 6 bis 8 ms über dem Starttelegramm für die Rückfrage | 0 → 0 | 0 → 0 |

Bei früher Pause fiel in allen acht direkten Läufen der Abbruch auf
die eingespielte Antwort zur ausgelassenen ersten Abfrage. Der
[Vergleich mit einem antwortenden Gegenüber](../tests/test_bde_early_pause.py)
trennt die beiden Effekte für Ein und Aus. Sechs gemeinsam empfangene
Telegramme verwerfen die bisherige Zeitmessung. Ohne unangeforderte
Antwort blieb derselbe Auftrag aktiv. Erst nach drei weiteren
vollständigen Umläufen (14,7 s) gab HA die erste Vorabfrage aus.
Beide Aufträge wurden im Test bestätigt. Eine unangeforderte Antwort
beendete beide Vergleichsläufe vor der ersten Ausgabe.

In der neuen direkten Variante endete einer der vier Versuche mit
geplanter Pause am Stellbefehl bereits vor der ersten Abfrage. In den
anderen drei Fällen hielt HA den Stellbefehl zurück. Bei den vier Pausen
an der Rückfrage blieb der bereits übergebene Stellversuch unbestätigt
und ein weiterer Auftrag gesperrt. Dreimal lag eine vorbereitete
Rückfrage außerhalb des Zeitbudgets. Einmal endete der Ablauf bereits
vor der Übergabeprüfung. Deshalb führen die [Diagnosen](DIAGNOSTICS.md)
die fehlende Bestätigung und den lokalen Abbruchgrund getrennt.

Die feste Wiedergabe misst, ob die vorgesehenen Zeitfenster nutzbar
waren. Die kleine Stichprobe belegt keine Erfolgsquote am Gerät. Die
unterschiedlichen Ergebnisse des getrennten Modells bei früher Pause
lassen keine Empfehlung für einen Wechsel des Empfangswegs zu.

### Antworten nur auf gestellte Anfragen

Eine zweite Reihe mit HA 2026.12.0 verglich sechs Paare mit jeweils
zehn simulierten Umläufen. Die lokale Gegenstelle erhielt nur die Namen
und Zeitpunkte zugelassener Schritte. Erst dann plante sie die passende
Antwort 21 ms später ein. Erst ein zugelassener Stellversuch änderte
die folgenden simulierten Zustandsmeldungen. Dadurch konnten sich die
beiden Eingangsfolgen eines Paares nach der ersten abweichenden
Entscheidung unterscheiden. Die zwölf Läufe sind getrennt von der
festen Wiedergabe zu bewerten.

Der direkte Empfänger nutzte den HA-Auftrag mit Ausgabe im Speicher.
Das [getrennte Modell](../tools/p2_handoff.py) prüfte nun ebenfalls
die Zeit seit dem letzten leeren Eingang. Dort zählt allein die
Entscheidung des Modells. Die Simulation übertrug keine Befehlsbytes.

| Versuch | Direkter Empfänger | Getrenntes Modell |
|---|---|---|
| Ohne eingefügte Pause, Ein und Aus | Beide bestätigt | Ein nach der ersten Vorabfrage abgebrochen, Aus vor der ersten |
| Frühe Pause von 228 bis 233 ms, Ein und Aus | Beide nach drei neuen Umläufen bestätigt | Ein nach drei neuen Umläufen, Aus im ersten vorgesehenen Fenster bestätigt |
| Pause zum geplanten Stellversuch, Ein | Beide Vorabfragen erfolgt, Stellversuch zurückgehalten | Bereits vor der ersten Vorabfrage abgebrochen |
| Pause zur geplanten Rückfrage, Aus | Stellversuch ohne Bestätigung, Folgeauftrag gesperrt | Bereits nach der ersten Vorabfrage abgebrochen |

Nach der frühen Pause las der direkte Empfänger jeweils sechs Telegramme
in einem Block mit 82 Bytes. Die erste Vorabfrage verschob sich um
14,7 s. Beim getrennten Modell kamen diese sechs Telegramme einzeln an.
Warum sich dort nur Ein verschob, bleibt offen. In beiden Vergleichsläufen
ohne eingefügte Pause scheiterte das Modell an der lokalen Zeitprüfung.
Die beiden später geplanten Störungen erreichten im Modell den jeweiligen
Prüfschritt gar nicht. Aus diesen Einzelbeobachtungen folgt weder eine
höhere Zuverlässigkeit des getrennten Empfangs noch ein Grund, die
Fristen zu verlängern. Die Abnahme am vorgesehenen HA-Empfänger steht aus.

### Zeit bis zum Ende der passiven Prüfung

Über den [optionalen Kurzvergleich](DIAGNOSTICS.md#empfangszeiten-der-p2)
lassen sich drei Anteile für dasselbe Paar aus Anfrage und Antwort
zu `02D9` trennen. HA prüft dafür kurz den Eingang. Die Zeit von der
letzten Leerprüfung bis zur TCP-Übergabe ist eine Obergrenze für die
lokale Wartezeit. Danach folgen die Warteschlange und die passive
Auswertung. Für die [Grenzfälle](../tests/test_p2_socket_readiness.py)
zählt der erste Abschnitt, in dem seit der Leerprüfung mindestens
1,5 ms verstrichen sind.

Drei lokale Vergleiche mit HA 2026.12.0 enthielten jeweils 300 Blöcke
in 15 Sekunden. Die Telegrammfolge beruht auf einer aufgezeichneten
Runde. Betriebswerte und Abstände wurden simuliert. Die letzten drei
Spalten zeigen jeweils die Anteile des langsamsten vollständigen Paars.

| Versuch | Paare unter 1,5 ms | Vor der Übergabe | Warteschlange | Auswertung |
|---|---:|---:|---:|---:|
| Ohne eingefügte Pause | 3 von 3 | 781 µs | 82 µs | 75 µs |
| Pause vor der geplanten Antwort | 2 von 3 | 8.365 µs | 50 µs | 32 µs |
| Pause nach der Übergabe | 0 von 3 | 465 µs | 8.821 µs | 35 µs |

Im zweiten Versuch überschnitt sich nur eine der drei Pausen mit dem
tatsächlichen Sendezeitpunkt des Simulators. Die beiden anderen begannen
erst danach. In keinem Lauf erreichte die bisherige Beobachtung der
Lesebereitschaft 14 ms. Damit können Zeitverluste für einen Auftrag
relevant sein, obwohl der 14-ms-Zähler bei null bleibt. Die lokale
Gegenstelle erhielt in allen drei Läufen zusammen null Nutzdaten von HA.
Beim ersten Aufbau lieferte eine Beobachtung kein Ergebnis. Der Vergleich
begann anschließend in allen drei Läufen um 60 ms versetzt.

Selbst ein rechtzeitig ausgewertetes Paar garantiert kein Sendefenster.
Erforderlich bleiben die vorherigen Umläufe, der passende Zustand und
die aktuellen Prüfungen des Auftrags. Die [optionale Messung](../custom_components/proxon_hesp/hesp/readiness.py)
hat eigene Zeitstempel und erteilt keine Berechtigung.

### Zusammenhängende Fenster für die Intensivlüftung

Sieben lokale Läufe unter Home Assistant 2026.12.0 verglichen die
[beiden Zähler](DIAGNOSTICS.md) über jeweils 45 Sekunden. Der Simulator
spielte zehn Umläufe mit nachgebildeten Betriebswerten über eine lokale
TCP-Verbindung ein. Pro Lauf kamen 14.300 Bytes in 900 Empfangsblöcken an.
HA schickte der Gegenstelle in allen Läufen zusammen null Nutzdaten.

Die Zahlen geben die längste ununterbrochene Folge je Lauf wieder.
Bei der zweiten Reihe prüfte der Simulator seine Sendezeit häufiger.
Die Empfangslogik blieb unverändert. Die Pausendauer ist die gemessene
Unterbrechung der HA-Ereignisschleife.

| Takt des Simulators | Geprüfte Richtung | Eingefügte Pause | Ab Übergabe | Zusätzlich ab leerem Eingang |
|---|---|---|---:|---:|
| Erste Reihe | Ein | Keine | 0 | 0 |
| Erste Reihe | Ein | Sieben Pausen | 0 | 0 |
| Erste Reihe | Aus | Keine | 1 | 1 |
| Gleichmäßiger | Ein | Keine | 5 | 5 |
| Gleichmäßiger | Ein | 9,3 ms | 2 | 2 |
| Gleichmäßiger | Aus | Keine | 5 | 3 |
| Gleichmäßiger | Ein | 5,3 ms | 5 | 2 |

Im letzten Lauf blieben ab Übergabe fünf Fenster in Folge übrig.
Bei der zusätzlichen Prüfung ab dem leeren Eingang waren es nur zwei.
Der [Offline-Test](../tests/test_p2_socket_readiness.py) prüft den
Unterschied mit vorgegebenen Zeitstempeln. Eine Verzögerung bis genau
1,5 ms ab TCP-Übergabe unterbricht beide Folgen. Die beiden Vergleiche
enden jetzt zum selben Zeitpunkt. Die gemessenen Längen
schwanken mit der Auslastung des Testrechners. Für die Abnahme fehlen
weiterhin die Messung am HA-Empfänger und ein begleiteter Schaltversuch.

Die [Auswertung am Messende](DIAGNOSTICS.md#vier-zeitfenster-für-die-intensivlüftung)
trennt den Höchstwert von der letzten zusammenhängenden Folge.
Der Offline-Test deckt beide Richtungen ab. Nach einem Verdichterstart,
einem gebündelten Empfang, mehr als 350 ms Stille oder einem noch offenen
Fenster bleibt `at_end.four_closed_for` leer. Dasselbe gilt, wenn die
letzte Leerprobe fehlt oder verspätet war. Drei Fenster und ein weiteres
nach einer Unterbrechung ergeben keine Viererfolge.

In 0.19.1 prüfen beide Vergleiche zusätzlich die
[Drehzahlen beider Lüfter](../tests/test_p2_boost_timing.py) in jedem
gewerteten Umlauf. Auch bei passenden Stellwerten scheiden Umläufe mit
fehlender Drehzahl, Stillstand oder ungültigem Messwert aus. Eine
[ungültige Einzelmessung](../tests/test_boost_trial_context.py) bleibt
zwischen zwei Diagnoseexporten erkennbar. An der 45-Sekunden-Grenze
unterscheidet der [Empfangstest](../tests/test_p2_socket_readiness.py)
einen über die Grenze verteilten Block von einem vollständig danach
eingetroffenen Block. Nur der erste kann die Folge noch unterbrechen.
Diese Prüfungen betreffen die passive Einschätzung der Zeitfenster.
Sie ändern keine Sendeberechtigung.

### Zeitaufwand der Telegrammprüfung

Für ein einzelnes unveränderliches Telegramm nutzt der Empfänger das
Ergebnis der Rahmen- und Prüfsummenprüfung auf beiden Zeitachsen.
Reihenfolge, Fristen und erwartete Antworten bleiben getrennte Prüfungen.
[Geteilte oder gebündelte Blöcke](../tests/test_bde_window.py) durchlaufen
weiter beide Parser. Im erneuten Vergleich der 22 getrennten Abschnitte
mit 200.152 gemeinsamen Bytes stimmten die Diagnosezähler vor und nach
der Änderung nach jedem der 37.531 Verarbeitungsschritte überein.
Dabei zählen die Zeit des Testzugangs sowie UTC und Laufzeit derselben
HA-Aufnahme als drei Auswertungen desselben Abschnitts.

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

[Beschädigte Rückmeldungen](../tests/test_bde_damaged_feedback.py) mit
erkennbarer Quelle und falscher Länge oder Prüfsumme entziehen einem davon
abhängigen Auftrag die Grundlage. Sie liefern keinen neuen Messwert.
Die Prüfung unterscheidet etwa `118007/0191` von der BDE-Antwort
`124000/0191`. Ein gültiger Wert im selben Empfangsblock hebt die Sperre
nicht auf. Dafür braucht es eine spätere, eigenständig datierte Meldung
der betroffenen Größe. Bei den Lüfterstellwerten müssen beide Angaben
aus derselben Meldung stammen. Ein abgebrochener Auftrag läuft danach
nicht weiter.

Nach erneuter Auswahl des Referenz-BDE bleiben reguläre Messwerte und
Aufnahmen erhalten. Die Bedienung wartet auf die erforderlichen neuen
Meldungen seit der Auswahl. Der lokale Upgrade-Test spielt dafür auch
nach der Einrichtung laufend simulierte Telegramme ein.

### Verspätete Verarbeitung vor der Intensivlüftung

In 0.19.1 darf die erste, noch ungesendete
[Vorabfrage von `019A`](../tests/test_bde_queued_baseline.py) nach dem
Lesen der Dauer (`0195`) einmal auf den nächsten regulären Umlauf warten.
Das gilt nur, wenn der Auslöser rechtzeitig einging und die Wartezeit
in Home Assistant das verbleibende Zeitfenster verbraucht hat. In diesem
Fenster geht nichts heraus. Die Diagnose `boost_baseline_wait_us` zeigt
die Zeiten bis zum Empfang und bis zur Verarbeitung in Mikrosekunden.

Der nächste Umlauf muss vollständig und störungsfrei sein. Die verbleibende
Zeit muss für Vorabfrage, Stellbefehl und Bestätigung ausreichen. Für jede
Sendung gilt weiterhin die Grenze von 1,5 ms. Ein zweites verpasstes
Fenster beendet den Auftrag. Bereits gesendete Telegramme werden nie
wiederholt. Bei fehlender Bestätigung des Ausschaltens bleibt die
[angeforderte Richtung](BDE_AUTOMATION.md) auch nach dem Neustart sichtbar.

### Abbruch nach der Vorabfrage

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
100 ms nach dem Starttelegramm. Bei beiden Fristen zählt die mögliche
Wartezeit vor der TCP-Übergabe mit. Empfang und Verarbeitung werden
getrennt geprüft. Verzögert sich die Ausführung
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
bestanden die damalige Prüfung. Alle zehn Vertauschungen innerhalb eines Laufs
und alle sechs Mischungen zwischen den beiden Läufen wurden abgewiesen.

Mit der zusätzlichen Zeitprüfung wurde dieser Vergleich in zwei neuen
lokalen HA-Läufen wiederholt. Beide vollständigen Folgen bestanden.
Alle zehn Vertauschungen und sechs Mischungen scheiterten erneut. Der
Vergleich prüft auch, ob die letzte Meldung vor dem Start, die Bestätigung
von Ein und die erste Abfrage zum Ausschalten zeitlich zusammenpassen.
Die [Tests zum Exportvergleich](../tests/test_verify_bde_boost.py)
decken zudem widersprüchliche Restzeiten und Messabstände ab.
Der zeitliche Ablauf war simuliert. Die Anzeige am BDE und der Empfang
am installierten HA-System müssen separat geprüft werden.

Für den aktuellen Nachweis müssen Anforderung und gemeldete Reglerstufe
in den drei Exporten jeweils **3 → 4 → 3** zeigen. In den
[lokalen Gegenproben](../tests/test_verify_bde_boost.py) blieben alle
acht gespeicherten Lüfterrunden erhalten, obwohl nach dem Ausschalten
eine andere oder unbekannte Reglerstufe eintraf. Auch ein einzelner
ungültiger Wert für Drehzahl oder Ansteuerung eines Lüfters verhinderte
den Nachweis, bis sein gültiger Ersatz eintraf. Die Reihenfolge zählte
auch bei zwei Meldungen im selben Empfang. Eine ältere Reihe ohne
`bde_boost_fan_state` ergibt `incomplete historical_evidence`. Das gilt
in 0.19.1 auch für Reihen ohne
`bde_boost_trial_context`. Die frühere Auswertung bleibt für die damals
erfassten Signale gültig. Für fehlende Exporte keinen Schaltvorgang
wiederholen.

Der Vergleich prüft zusätzlich die Wechsel der Intensivmeldung in `01F8`.
Ein vollständiges Ein und Aus zwischen dem ersten Export und dem ersten
HA-Auftrag kann bei durchgehendem Empfang unbemerkt bleiben, weil die
späteren HA-Aufträge die beiden früheren Lüfterverläufe ersetzen.
Im [lokalen Versuch](../tests/test_boost_trial_context.py) blieben sogar
die Auftragskennungen und gesendeten Datenmengen plausibel.
Deshalb muss `bde_boost_trial_context.flag_changes` zwischen je zwei
Exporten um genau eins steigen. Frühere Wechsel vor dem ersten Export
spielen keine Rolle. Zusätzliche Wechsel oder ein fehlender Einzelwert
ergeben `incomplete flag_changes`. Fehlt der Zähler in der gesamten
Reihe, bleibt der aktuelle Nachweis mit `incomplete historical_evidence`
offen. Der Zähler beginnt mit jeder neuen Meldereihe bei null.
Direktantworten auf `019A` zählen dabei nicht mit.

Die [Gegenproben für den laufenden Betrieb](../tests/test_boost_trial_context.py)
ändern jeweils genau einen Umlauf zwischen zwei korrekten Schaltfolgen.
Einmal fiel die Anforderung auf 3, einmal die Reglerstufe. In zwei
weiteren Fällen fiel nur eine der beiden Ansteuerungen auf 52 %.
Alle vier simulierten Versuche hatten passende Anfangs- und Endwerte.
Der [Exportvergleich](DIAGNOSTICS.md#drei-diagnoseexporte-zur-intensivlüftung-vergleichen)
prüft deshalb auch die abgeschlossenen Ein-Runden nach der zweiten
Folgerunde. Zwei Zähler reichen dafür aus. Eine Abweichung lässt die
Abnahme offen. Ihre Ursache ist damit noch ungeklärt.

Für die acht Anfragen vergingen in einem Durchlauf zwischen 0,298 und
1,651 ms vom Absenden des Starttelegramms im Simulator bis zum Empfang
der jeweiligen Anfrage im Simulator. Darin sind beide Transportwege
enthalten. Diese frühere Messung begann vor der TCP-Übergabe an HA.
Die [ergänzte lokale Prüfung](#lokale-wartezeit-vor-dem-empfang)
kann die Ankunftszeit am Bus ebenfalls nicht garantieren.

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

Der [Offline-Vergleich](../tools/verify_bde_boost.py) verlangt die
passende Richtung beider Drehzahlen in der zweiten Folgerunde gegenüber
der Ausgangsrunde. Eine unveränderte oder gegenläufige Drehzahl ergibt
`incomplete fan_response`. Die Prüfung verwendet keine feste Mindestdrehzahl
und bestimmt keinen Volumenstrom. Der Ablauf am Gerät bleibt unverändert.

Die [Tests zur Zuordnung](../tests/test_bde_boost_response.py) prüfen
auch verlorene und widersprüchliche Meldungen. Bei der [Wiedergabe über
den HA-Schalter](../tests/test_bde_operation_captures.py) laufen manuelle
und ereignisbezogene Aufnahmen samt Markierungen in beiden Richtungen
weiter. Auch bei Abbruch und unbestätigter Rücklesung enthält die
Aufnahme jedes empfangene Telegramm genau einmal. Das Ergebnis am Referenzgerät
über den vollständigen HA-Bedienweg steht weiter aus.

### Verdichter zwischen den beiden Schaltvorgängen

Bei einer längeren Intensivlüftung liegen zwischen den beiden Ausschnitten
der Lüfterreaktion weitere Meldungen. Im [HA-Test](../tests/test_boost_compressor_series.py)
blieben alle acht Randwerte bei null, selbst wenn dazwischen einmal
2.350 U/min, ein ungültiger Wert oder gar keine Drehzahl ankam.
Die [Auswertung der drei Exporte](DIAGNOSTICS.md#drei-diagnoseexporte-zur-intensivlüftung-vergleichen)
prüft deshalb auch die Zähler aller abgeschlossenen Runden in dieser
Empfangsfolge. Das betrifft nur den Nachweis, die Freigaben bleiben gleich.

Die erneute Auswertung der 313 überlappenden Exporte ergab 26 vollständige
Folgen von Aus über Ein bis Aus mit fünf verschiedenen Endzeitpunkten.
Für jede Folge wurden die Runden vom letzten Aus vor dem Start bis zum
ersten Aus danach geprüft. Alle darin zugeordneten Meldungen auf `051C`
enthielten null U/min. Die Zeiten sind Empfangsabstände zwischen dem
ersten Ein und dem ersten folgenden Aus, gerundet auf Millisekunden.

| Dauer | Exporte | Zuordnung der Verdichterdrehzahl |
|---|---:|---|
| 19,800 s | 7 | Eine zusätzliche Stufenanforderung 508 ms vor dem ersten Ein unterbricht die Zuordnung zwischen Drehzahl und Schaltmeldung. |
| 34,405 s | 1 | Zwei Schaltmeldungen liegen nur 3,400 s auseinander. Die Meldereihe beginnt neu. |
| 34,241 s | 8 | Zwischen zwei Drehzahlmeldungen liegen bis zu 7,108 s. Ein Ausschnitt beginnt außerdem zu spät für die erste Drehzahl. |
| 48,976 s | 7 | Je eine zuordenbare Nullmessung in zwölf Runden einschließlich beider Aus-Meldungen. |
| 43,749 s | 3 | Bis zu 7,289 s zwischen Drehzahlmeldungen und bis zu 2,279 s Vorlauf zur Schaltmeldung. |

Die sieben Ausschnitte der längsten Folge zeigen denselben Vorgang.
Die Zuordnung belegt die empfangenen Messpunkte. Sie lässt offen, was
zwischen den Messungen geschah oder von wo aus geschaltet wurde. Die
Prüfung bei laufendem Verdichter bleibt gesondert vorzubereiten.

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

Ab 0.19.2 gilt nach lokaler Übernahme in **Eco Winter** zusätzlich der
[beobachtete Aus-Zustand](#eco-auswahl-und-luftstufenvergleich) auf Stufe
2 oder 3. In allen drei Runden muss `01F8` Aus melden und `00E1` mit
`0208` übereinstimmen. Bei den vier kontextabhängigen Eco-Winter-Zuordnungen
für Stufe 2 müssen auch Reglerwort, Ventilwort und Verdichterlauf passen.
Für die beiden [Eco-Winter-Wörter der Stufe 3 (Englisch)](DATA_POINTS.md)
`1a130092` und `1a930082` prüft HA die vorangehende Betriebsart und
verlangt beim Abgleich ebenfalls einen gleichbleibenden Kontext.
Die [Simulation der lokalen Übernahme](../tests/test_bde_ha_boost_transitions.py)
prüft auch die Rückkehr zu Komfort. Weder die gespeicherte Eco-Stufe noch
die Ursache des Endes lassen sich aus diesem Abgleich ableiten.

Die [zusätzlichen Komfort-Fälle](../tests/test_bde_boost_recovery_context.py)
sind mit nachgestellten Telegrammfolgen geprüft. In 312 von 313 früheren
HA-Exporten ergab sich bereits mit der allgemeinen Zuordnung ein stabiler
Wert. Der zusätzliche Pfad änderte dort weder den ersten Treffer noch
das Ergebnis. Die vier ergänzenden Reglerwörter kamen in dieser Auswahl
gar nicht vor. Ein Mitschnitt mit einem solchen Verlauf bleibt offen.

### Neustart nach fehlender Quittung

Beim [passiven Abgleich](../tests/test_bde_recovery.py) müssen auch
geteilte Starttelegramme `02D9` die Zeitprüfung bestehen. Vom ersten
bis zum letzten Byte muss der gesamte mögliche Abstand 3,5 bis 6,5
Sekunden pro Runde und 13 bis 17 Sekunden für drei Runden betragen.
Das gilt beim Eingang und bei der Verarbeitung in HA. Ein Entzug der
Bedienrechte verhindert keinen rein passiven Abgleich derselben Anlage.

Auch in Komfort müssen Betriebsart, Intensivmeldung, Anforderung und
Reglerstufe beim Abgleich jünger als sechs Sekunden sein. In beiden
[Neustartfällen](../tests/test_bde_eco_passive_recovery.py) hielt ein
verzögertes Teiltelegramm nach der dritten Runde den Empfang aufrecht.
Der offene Auftrag bleibt bei abgelaufenem Lüftervergleich gesperrt,
bis erneut frische, übereinstimmende Werte vorliegen. Bereits entzogene
Bedienrechte bleiben dabei entzogen.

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

### Zwei mögliche Ergebnisse desselben Abbruchs

Der [lokale Wiederanlauftest](../tools/check_p2_interruption.py) benötigt
einen privaten HA-Diagnoseexport mit mindestens einem vollständigen
P2-Umlauf im passiven Empfangspuffer. Der Test übernimmt nur die geprüfte
Folge der 98 Telegrammköpfe und die Längenangaben der Abfragen. Messwerte,
Antworten und Zeitabstände sind simuliert. Der Export liefert weder ein
Verbindungsziel noch einen Zeitpunkt zum Senden.

In einer Umgebung mit denselben Abhängigkeiten wie im
[HA-Wechseltest](CONTROL_UPGRADE.md#reproduzierbarer-wechseltest) beide
Richtungen getrennt aus dem Projektverzeichnis prüfen.

```sh
python tools/check_p2_interruption.py /pfad/zur/kopie.json
python tools/check_p2_interruption.py /pfad/zur/kopie.json --start-active
python tools/check_p2_interruption.py /pfad/zur/kopie.json --before-set
python tools/check_p2_interruption.py /pfad/zur/kopie.json --before-set --start-active
```

Jeder Aufruf erzeugt ein eigenes temporäres HA-Verzeichnis. Nach dem
ersten Start löst der zweite Prozess über den HA-Schalter ein Einschalten
oder mit `--start-active` ein Ausschalten aus. Der lokale Simulator prüft
die beiden Vorabfragen und beendet den Testprozess direkt nach Empfang
des Stellbefehls, bevor er ihn quittiert. Mit `--before-set` beendet er
ihn bereits nach Empfang der zweiten Vorabfrage, ohne darauf zu antworten.
So sieht der Simulator genau einen oder keinen Stellbefehl. In beiden
Fällen ist auf der Festplatte nur die offene Reservierung belegt.
Ein nicht erreichtes Zeitfenster lässt den Test scheitern. Die Integration
verwendet ihre regulären Fristen.

Zwei getrennte Kopien dieses Abbruchstands erhalten beim Neustart jeweils
eine stabile Meldereihe mit Ein oder Aus. In jeder Kopie prüft ein weiterer
Start das gespeicherte Ergebnis. Damit ergeben sich sechs HA-Starts je
Durchlauf. Für beide Kopien gilt Folgendes.

- Vor dem Abgleich bleibt der Schalter gesperrt. HA sendet auch nach der
  Klärung und beim nächsten Start keine Nutzdaten an den Simulator.
- Der Schalter übernimmt den gemeldeten Zustand. Bei Ein bleibt die Restzeit
  unbekannt, bei Aus beträgt sie null. Die Vorabfrage der Dauer reicht für
  eine Schätzung nach dem Neustart nicht aus.
- Der Auftragsstatus wechselt von `unconfirmed` zu `reconciled`. Im
  Journal bleibt das ursprüngliche Ergebnis unter derselben Kennung
  unbestätigt. Eine Rücksicherung des alten offenen Stands fällt beim
  [Vergleich der Journale](CONTROL_UPGRADE.md#dateien-offline-prüfen) auf.
- Die SQLite-Prüfung kontrolliert die Datenbank und die bisherigen
  Zustandszeilen des Schalters und des Auftragsstatus. Beide
  Entitätskennungen bleiben erhalten.

Mit Home Assistant 2026.12.0 bestanden alle vier Durchläufe mit zusammen
24 lokalen Starts. Der Recorder erkannte beim Öffnen der Kopien jeweils
die absichtlich unterbrochene Sitzung.
Die Datenbankprüfung und der Vergleich der Verlaufszeilen bestanden
jeweils. Bei allen acht Wiederanläufen blieben die frühere Auftragskennung
und das unbestätigte Ergebnis erhalten. Auf den Verbindungen nach dem
Abbruch empfing der Simulator jeweils null Nutzdatenbytes von HA.

Der [ergänzende Test ohne Bedienrecht](../tests/test_p2_restart_permissions.py)
entzieht nach einer fehlenden Quittung das Recht im Optionsdialog.
Zwei Runden vor dem Neuladen zählen nach dem Verbindungswechsel nicht
weiter. Der Abgleich hebt die Reparaturmeldung auf, der Schalter bleibt
ohne Bedienrecht gesperrt.

Mit `--revoke-boost` prüft der [Prozesstest](../tools/check_p2_interruption.py)
denselben Rechteentzug nach einem echten Abbruch der lokalen HA-Kopie.
Die Option lässt sich mit `--before-set` und `--start-active` kombinieren.
Ein zusätzlicher Start entzieht das Recht über den HA-Optionsdialog,
während der Auftrag noch ungeklärt ist. Alle sieben Starts verwenden
dieselbe Gerätebindung. Zwei getrennte Kopien prüfen danach die Rückkehr
mit gemeldeter Intensivlüftung Ein und Aus sowie je einen weiteren Neustart.

- Die Reparaturmeldung bleibt bis zum passiven Abgleich sichtbar. Das
  ursprüngliche Ergebnis im Journal bleibt unbestätigt.
- Der binäre Sensor muss weiterhin Ein oder Aus melden. Der Schalter
  bleibt gesperrt, auch nach erneutem Start. Seine bisherige
  Entitätskennung und die alten Zeilen im Recorder bleiben erhalten.
  Neue nutzbare Schalterzustände sind ohne Recht unzulässig.
- Auf keiner Verbindung nach dem Abbruch darf HA Daten senden.

### Wenn die Gateway-Zuordnung wechselt

Die [Tests des Einrichtungsdialogs](../tests/test_p2_reconfigure.py)
prüfen den alten und den neuen Anschluss vor der Verbindungsprobe und vor
dem Speichern. Ein laufender oder ungeklärter BDE-Auftrag verhindert den
Wechsel. Ein gespeicherter Uhrenauftrag bindet den Eintrag auch nach
Abschluss. Nach einem zulässigen Anschlusswechsel müssen das P2-Referenzgerät,
die einzelnen Bedienrechte und die automatischen Uhrenoptionen erneut
ausgewählt werden. Die Auswahl des Referenzgeräts ermöglicht bereits die
manuelle Zeitkorrektur. Eine reine Umbenennung erhält die Rechte.

Die [Tests des Auftragsstatus](../tests/test_bde_status_details.py)
lassen das abgeschlossene Protokoll des bisherigen Anschlusses unverändert.
Nach erneuter Freigabe am neuen Anschluss meldet HA auch Aufträge, die
bereits erfüllt sind oder vor dem Senden abgelehnt werden. Für diese Fälle
entsteht kein neuer Journaleintrag. Ein ungeklärter Auftrag mit
abweichender Zuordnung sperrt die Bedienung weiterhin.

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

Die [Tests mit der HA-Entitätsregistrierung](../tests/test_p2_control_registry.py)
prüfen den Entzug der Bedienmöglichkeit unmittelbar vor dem nächsten
Sendefenster. Deaktivieren, sofortiges Wiederaktivieren oder Entfernen
des Schalters verhindert den nächsten Schritt beim Ein- wie beim
Ausschalten. War der Befehl bereits unterwegs, bleibt die Bestätigung
offen. Auch ein früheres Ergebnis „bereits eingestellt“ verfällt beim Entzug.

## Erster begleiteter HA-Test der Intensivlüftung

Für die Abnahme von 0.19.1 müssen die drei Diagnoseexporte
auch die [Prüfbedingungen](DIAGNOSTICS.md#lüfterreaktion-bei-intensivlüftung)
durchgehend belegen. Dazu gehören Komfort, 21,0 °C Soll, das Ventilwort
`25000000` und positive Drehzahlen beider Lüfter. Weicht zum Beispiel
der Sollwert zwischen zwei Exporten kurz ab, bleibt der Nachweis offen,
auch wenn beim Export wieder 21,0 °C anliegen. Die Zähler dienen der
nachträglichen Prüfung und lösen keine Schaltung aus.

1. Vorab Testfenster, beide Schaltvorgänge und den manuellen Abbruch am BDE
   vereinbaren. Nur einen zusätzlichen steuernden Zugang nutzen. Konkurrierende
   Automationen ausschließen. Empfang und Ausgangswerte am BDE und in HA
   vergleichen. Erwartet werden Komfort, 21,0 °C Soll, Intensivlüftung Aus,
   30 Minuten voreingestellt und Stufe 3. Zuerst bei natürlichem Stillstand
   prüfen. Vorab die [passive Momentaufnahme](DIAGNOSTICS.md#zeitfenster-und-ausgangszustand-der-intensivlüftung)
   für den tatsächlichen HA-Empfänger dokumentieren. Im Entwicklungsstand
   zusätzlich die [45-Sekunden-Messung](DIAGNOSTICS.md#vier-zeitfenster-für-die-intensivlüftung)
   für die vorhandene Ausgangslage abschließen und beide Höchstwerte
   sowie `at_end` sichern. Die [gespeicherte Antwort prüfen](DIAGNOSTICS.md#gespeicherte-messung-offline-prüfen).
   Nur bei `four_closed_for: turn_on` und weiterhin
   passenden aktuellen Werten den begleiteten Versuch erwägen.
   Keine Schaltung zum Erzeugen des Gegenfalls.
   Vor dem Auftrag den ersten Diagnoseexport sichern und mit
   `python3 tools/verify_bde_boost.py --baseline /pfad/vorher.json` prüfen.
   Bei einem unvollständigen Ausgangsbefund den Versuch verschieben.
   Einen Lauf bei
   aktivem Verdichter erst mit dafür geeigneter und gesondert freigegebener
   Version planen.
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

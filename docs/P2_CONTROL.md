# P2-Bedienung in Version 1.0

Unter **Einstellungen → Geräte & Dienste → PROXON HESP → Konfigurieren**
den P2-Eintrag auswählen und die BDE-Bedienung öffnen. Sechs Rechte sind
einzeln wählbar. Bestehende Rechte bleiben erhalten. Die Kühlfreigabe
ist nach einem Update zunächst deaktiviert.

| Betriebsart | Wärmeelemente | Aktive Kühlung | Zentrales Soll | Lüftung |
| --- | --- | --- | --- | --- |
| Komfort | Ja/Nein | Ja/Nein | 18–30 °C | Intensivlüftung |
| Eco Winter | Ja/Nein | entfällt | 18–30 °C | feste Stufe 1–4 |
| Eco Sommer | entfällt | Ja/Nein | 18–30 °C | feste Stufe 1–4 |
| Ofen | Ja/Nein | entfällt | 18–30 °C | am BDE |
| Aus | entfällt | entfällt | entfällt | entfällt |

Ein fehlender Messwert bleibt unbekannt. „Entfällt“ beschreibt eine im
Menü fehlende Frage. Die Freigabe für Wärmeelemente sagt nichts darüber
aus, ob gerade ein Heizelement eingeschaltet ist.

### Freigaben und Intensivdauer automatisch anzeigen

Die optionale automatische Abfrage ist zunächst aus. Sie gilt nur für die
aktivierten Funktionen am P2-Referenzgerät und vergibt keine Schreibrechte.
Home Assistant verwendet die regelmäßigen Meldungen für Kühlfreigabe und
angeforderte Eco-Stufe. Für die Wärmeelemente vergleicht es die beiden
direkten Antworten `023F` und `028F`. In Komfort liest es die Vorwahl
`0195` auch bei ausgeschalteter Intensivlüftung. Die Vorwahl ist unabhängig
von der verbleibenden Laufzeit.

Nach dem Verbindungsaufbau und nach einem Betriebsartwechsel wartet HA auf
passende Meldungen. Bei gleichbleibendem Betrieb aktualisiert HA die
Einstellungen etwa alle zwei Minuten. Fällt eine Abfrage aus, bleibt der
bestätigte Wert bis zu fünf Minuten sichtbar. Bei einem Verbindungsabbruch
verwirft HA die Anzeige sofort. Eine Bedienung hat Vorrang und erfordert
weiterhin eine aktuelle Prüfung. Im rein passiven Betrieb bleibt die
automatische Abfrage ausgeschaltet.

## Betriebsart und Freigaben

HA beobachtet den Bus bereits vor dem Wechsel. Die Luftstromkarte
zeigt den Fortschritt über den **BDE-Auftragsstatus** an.
Der Wähler liest die aktuelle Betriebsart, schreibt die neue Betriebsart
einmal und liest sie direkt zurück. Alle drei Telegramme betreffen nur
`0191`. Sobald das BDE die neue Betriebsart zurückmeldet, zeigt der
Wähler sie an und der Aufruf von `select.select_option` endet.

HA prüft im Hintergrund die regulären Meldungen zur Betriebsart und
Intensivlüftung. Bis dahin bleibt der Auftrag offen. Automationen können
mit `proxon_hesp.require_bde_result` auf die Bestätigung desselben
Auftrags warten. Ein Schloss an der
Luftstromkarte bedeutet, dass HA den aktuellen Wert kennt und die
Bedienung gerade gesperrt ist. Warte, bis das Schloss verschwindet.
Bei Verbindungsverlust oder fehlender aktueller Betriebsart zeigt der
Wähler weiterhin „Nicht verfügbar“.

Die drei Telegramme können in denselben Busumlauf fallen. Ist nach rund
zehn Sekunden noch keine erste Abfrage möglich, bricht HA ab.
Ein solcher Abbruch vor der ersten Abfrage löst keine Änderung aus.

Nach einem unbestätigten Wechsel gleicht HA die Betriebsart mit drei
neuen, übereinstimmenden Modusmeldungen ab. In Eco Winter kann die
angeforderte Luftstufe von der Reglerstufe abweichen. Das hindert den
Abgleich der Betriebsart nicht. Der ursprüngliche Auftragsstatus bleibt
im Protokoll erhalten.

Der Moduswähler ändert nur die Betriebsart. Für die Kombination gibt es
die Aktion **proxon_hesp.set_bde_mode**. Beispiel für einen Wechsel auf
Eco Winter mit ausdrücklicher Freigabe der Wärmeelemente

```yaml
action: proxon_hesp.set_bde_mode
data:
  config_entry_id: "DEIN_P2_EINTRAG"
  mode: eco_winter
  heat_elements: true
```

Ohne `mode` gilt das aktuelle Menü. Gültige Modi sind `comfort`,
`eco_winter`, `eco_summer`, `stove` und `off`. Mit `active_cooling` kann
die Kühlfreigabe im passenden Zielmenü mitgegeben werden. Für jedes
angegebene Feld ist das zugehörige Bedienrecht erforderlich. Ausgelassene
Freigaben lösen keinen Schreibbefehl aus.

Die Schritte laufen einzeln in der Reihenfolge Betriebsart, Wärmeelemente,
Kühlung. Bei einem kombinierten Auftrag liest HA beide Freigaben vor und
nach dem Moduswechsel und vergleicht die direkten Antworten. Bei einem
reinen Moduswechsel entfällt dieser Vergleich. Die Aktion
`proxon_hesp.set_bde_mode` wartet auf die reguläre Bestätigung. Ein lokaler Eingriff oder eine fehlende
Bestätigung beendet die Folge. Bereits ausgeführte Schritte bleiben bestehen.
Prüfe dann die aktuelle Anzeige am BDE. Mit `proxon_hesp.read_bde_permissions`
kannst du die Werte erneut lesen und eine offene Freigabe klären.

## Sollwert und Lüftung

Der zentrale Sollwert ist in Schritten von 0,5 °C einstellbar. Während der
Intensivlüftung bleiben Modus, Freigaben, Sollwert und Eco-Stufe gesperrt.
Der Verdichter darf laufen. Ein geeignetes Zeitfenster und aktuelle Werte
sind weiterhin erforderlich. Bei fehlender Bestätigung sendet HA keinen
zweiten Stellbefehl.

- [Eco-Auswahl](BDE_ECO.md) trennt gespeicherte Stufe, Anforderung und
  Reglerstufe. In beiden Eco-Modi können HA-Automationen die Stufen 1 bis 4
  per Zeitplan wählen. Eine eigene Stufe „Auto“ gibt es in HA nicht. Am BDE
  kann die angezeigte Stufe auch aus dem Wochenprogramm stammen. HA ändert
  diesen Plan nicht. In Komfort gibt es keine manuelle Stufenwahl.
- [Intensivlüftung](BDE_BOOST.md) hat ein gemeinsames Bedienrecht für
  Schalter und Dauer. Bei ausgeschalteter automatischer Abfrage kannst du
  die Vorwahl mit `proxon_hesp.read_bde_boost_preset` abrufen.
  Die Restzeit ist geschätzt.

## Nachweis am Referenzgerät

Die P2 meldete alle fünf Betriebsarten über 020A. Direkte Wechsel zwischen
Komfort und Eco Winter, Sollwerte von 20,5 und 21 °C und die Wärmeelemente
über 023F mit Kontrolle an 028F wurden am Referenzgerät beobachtet.
Beim Wechsel von Komfort auf Eco Winter blieben Wärmeelemente und
Kühlung in den direkten Antworten vor und nach dem Wechsel freigegeben.
Die anderen Moduswechsel und das Ändern der Kühlfreigabe über 022A
sind hierdurch nicht geprüft.
HA las in Komfort die Betriebsart über 0191, die Vorwahl über 0195
und die Kühlfreigabe über 022A. Die Rückmeldung 022C zur Kühlung ist
ein eigener Messwert. Mit der lokalen Zeitfensterkorrektur nach 1.0.0
änderte HA die [Vorwahl von 30 auf 35 Minuten und zurück](P2_CONTROL_QUALIFICATION.md#vorwahl-über-home-assistant-am-30-dezember-2026).
Das BDE bestätigte beide Werte durch direkte Rücklesung. Die
Intensivlüftung blieb ausgeschaltet.

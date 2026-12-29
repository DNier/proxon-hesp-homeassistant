# Wann endet das Aufheizen der T300?

**Heizende Warmwasser (Schätzung)** schätzt, wann das Kompressorrelais R2
wieder auf Aus wechselt. Eine Uhrzeit wie „Heizende ca. 18:25“ sagt weder,
wie viele Liter nutzbar sind, noch wann genug Wasser zum Duschen da ist.
Wer während des Aufheizens Wasser entnimmt, kann das Ende deutlich verschieben.

## Anzeige einschalten

1. In Home Assistant unter **Einstellungen → Geräte & Dienste → PROXON HESP**
   das T300-Gerät öffnen.
2. Unter den deaktivierten Entitäten **Heizende Warmwasser (Schätzung)**
   auswählen und aktivieren. Der Sensor ist in beiden Leseprofilen optional.
3. Die [T300-Karte](T300.md#dashboard) zeigt die Uhrzeit automatisch, sobald
   eine Schätzung vorliegt. Ein Tipp öffnet den Sensor. Die Karte nutzt die
   HA-Zeitzone und ordnet die Werte dem ausgewählten Speicher zu.

Die Entität liefert einen Zeitstempel. Bei Stillstand oder unklarem Verlauf
bleibt der Zustand **Unbekannt**. Bei einem fehlgeschlagenen Lesezyklus oder
nach 90 Sekunden ohne frische Daten ist der Sensor **Nicht verfügbar**.
Die Karte blendet die Zeit in beiden Fällen aus. Das Attribut
`valid_until` begrenzt die Gültigkeit der aktuellen Schätzung, auch wenn
die Karte keine weiteren Aktualisierungen erhält.

## Wann die Uhrzeit erscheint

- Die T300 meldet Software 0038, Betriebsfreigabe und einen gleichbleibenden
  Warmwasser-Sollwert aus Menü B von 48 bis 50 °C. Der Verdichter läuft,
  BOOST, Heizstab und Abtaurelais sind aus.
- Die Integration hat seit dem Aktivieren oder dem letzten Abbruch mindestens
  20 Minuten zusammenhängende Daten. Die Temperatur unten liegt unter Soll,
  die Fühler liegen höchstens 2 K auseinander und die Mitte höchstens 1 K
  über Soll. Der gewichtete Temperaturverlauf muss steigen.
- Die geschätzte Restzeit liegt vor der Rundung zwischen 5 und 45 Minuten.
  Die Voraussetzungen müssen weitere zwei Minuten erfüllt bleiben. Der
  Sensor rundet die Endzeit auf fünf Minuten. Bei Störungen, fallenden
  Temperaturen oder einem Plateau kann die Uhrzeit wieder verschwinden.

## Berechnung und Lernen

Bei neun beobachteten Abschaltungen erreichte der mittlere Fühler T21
den Sollwert im Median rund 28 Minuten vor dem Abschalten. Beim unteren
Fühler T20 waren es rund drei Minuten. Deshalb zählt T20 doppelt.

```text
Temperatur = (2 × T20 + T21) / 3
Abstand    = Sollwert aus Menü B + 0,15 K − Temperatur
Ende       = Messzeit + Abstand × Minuten pro Kelvin
```

Der Zuschlag von 0,15 K ist eine empirische Näherung für die gewichtete
Temperatur beim Abschalten. Der Median der Endzeiten aus den letzten zehn
Minuten glättet die Anzeige. Für den Trend vergleicht das Modell die letzten
fünf Minuten mit dem Abschnitt 15 bis 20 Minuten zuvor. Der Anstieg muss
mindestens 0,1 K betragen. Ein Rückgang um mehr als 0,2 K an einem Fühler in
fünf Minuten stoppt die Anzeige. Sprünge über 0,5 K zwischen zwei Messungen,
ein Sollwertwechsel oder ungültige Daten verwerfen die laufende Beobachtung.

Für den Trend speichert die Integration höchstens alle 20 Sekunden einen
Messpunkt. Für die [Prüfung auf Sprünge, Abkühlung und Lücken](../tests/test_t300_forecast_cadence.py)
zählt jede vollständige Messung, auch bei kürzeren Abständen. Sinkt etwa
T20 innerhalb weniger Sekunden von 49,7 auf 49,4 °C, verschwindet die
Prognose. Sobald alle Bedingungen wieder erfüllt sind, beginnt die
zweiminütige Bestätigungszeit von vorn.

Zu Beginn rechnet der Sensor mit etwa 50 Minuten pro Kelvin. Nach drei
geeigneten Abschaltungen verwendet er den Median aus bis zu sieben eigenen
Heizphasen. Pro Phase zählt ein Wert aus dem Abschnitt 30 bis 60 Minuten
vor R2 Aus. Dazu müssen mindestens zehn Minuten auswertbar sein, die Temperatur
gestiegen sein und die untere Temperatur sowohl in der letzten Messung
mit laufendem Verdichter als auch beim Abschalten höchstens 0,3 K vom
Sollwert abweichen.
Nur Werte zwischen 25 und 90 Minuten pro Kelvin werden übernommen.

Die Berechnung nutzt die regulären Messwerte des T300-Eintrags. Sie liest
keinen HA-Verlauf nach und veranlasst keine zusätzlichen Geräteabfragen oder
Schreibvorgänge. Über einen Neustart bleiben für denselben Eintrag und
Anschluss nur die gelernten Kennwerte nutzbar. Die laufende Heizphase muss
erneut beobachtet werden.

## Wie genau ist die Schätzung?

Beim zeitlich geordneten Nachspielen der gespeicherten Zustände einer T300
gab es in allen 13 auswertbaren Heizabschnitten zeitweise eine Schätzung.
In zwölf Abschnitten erschien sie mindestens 15 Minuten vor R2 Aus.
Genau 30 Minuten vor dem Abschalten war sie in vier Abschnitten sichtbar.

Die erste angezeigte Uhrzeit wich im Median um rund sechs Minuten vom
beobachteten Stopp ab. Bei den vier zeitlich letzten Abschnitten waren es
rund 16 Minuten. Im größten Ausreißer erschien eine um etwa 56 Minuten zu
frühe Uhrzeit. Der untere Fühler näherte sich dem Soll und kühlte wieder ab.
Die kleine Stichprobe enthält auch Abschnitte mit unbekanntem Heizbeginn.
Die Abtastung alle 30 Sekunden bildet den HA-Verlauf näherungsweise nach.

In sieben späteren Heizabschnitten wich die **damals in HA aufgezeichnete**
erste Schätzung im Median um rund sieben Minuten ab, im ungünstigsten Fall
um rund 55 Minuten. Beim Nachspielen derselben Abschnitte ohne übernommene
Lernwerte lag der Median je nach Abtastung bei rund 15 Minuten (30 Sekunden)
oder sieben Minuten (31 Sekunden). Kleine Unterschiede können entscheiden,
wann die erste Prognose erscheint. Aus den Zustandsänderungen lassen sich
die genauen Abstände aller Geräteabfragen nicht rekonstruieren.

Die Idee einer Zeitprognose mit beiden Fühlern haben wir auch bei
[Olf1337/ha-proxon-control](https://github.com/Olf1337/ha-proxon-control/blob/2e75ed45929bbbf9620e3ce99aedc5d34e8245d8/custom_components/proxon_control/coordinator.py#L280-L323)
gesehen. Zielgröße, Gewichtung und Prüfregeln unserer Schätzung beruhen auf
den beobachteten R2-Abschaltungen der eigenen T300.

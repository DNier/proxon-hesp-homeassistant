# Intensivlüftung in einer Home-Assistant-Automation

Eine Folgeaktion soll nur laufen, wenn die P2 die gewünschte Änderung für
diesen Aufruf bestätigt hat. Der Schalter allein reicht dafür nicht aus.
Er kann schon umspringen, während die Bestätigung der Reglerstufe noch
aussteht. Bei einem nicht verfügbaren Schalter kann Home Assistant den
Aufruf überspringen und trotzdem die nächste Aktion ausführen.

Prüfe zuerst die [Voraussetzungen für die Intensivlüftung](BDE_CONTROLS_UI.md),
darunter Komfort und 30 Minuten Vorwahl am BDE. Beide Beispiele erfordern
eine Version mit der Aktion `proxon_hesp.require_bde_result`. Sie steht in
0.18.1 noch nicht zur Verfügung.

Öffne den YAML-Editor einer einzelnen Automation. Behalte deinen Auslöser
bei und ersetze die beiden Beispiel-IDs durch den Schalter und den Sensor
**BDE-Auftragsstatus** derselben P2. Setze
`bde_ziel` zum Einschalten auf `"on"` oder zum Ausschalten auf `"off"`.

```yaml
mode: single
actions:
  - variables:
      bde_schalter: switch.proxon_bde_intensivluftung
      bde_status: sensor.proxon_bde_auftragsstatus
      bde_ziel: "on"
  - alias: Nur bei verfügbarem Schalter und ohne laufenden Auftrag fortfahren
    condition: template
    value_template: >-
      {{ bde_ziel in ['on', 'off']
         and states(bde_schalter) in ['on', 'off']
         and config_entry_id(bde_schalter) is not none
         and config_entry_id(bde_schalter) == config_entry_id(bde_status)
         and states(bde_status) in
             ['idle', 'confirmed', 'unchanged', 'aborted', 'reconciled', 'refused'] }}
  - if:
      - condition: template
        value_template: "{{ is_state(bde_schalter, bde_ziel) }}"
    then:
      - stop: Das Ziel ist bereits erreicht. Es gibt keinen neuen Auftrag.
  - action: "{{ 'switch.turn_on' if bde_ziel == 'on' else 'switch.turn_off' }}"
    target:
      entity_id: "{{ bde_schalter }}"
  - action: proxon_hesp.require_bde_result
    data:
      control: "{{ bde_schalter }}"
      expected: "{{ bde_ziel }}"
    response_variable: bde_ergebnis
  - alias: Nur nach einer bestätigten Änderung fortfahren
    condition: template
    value_template: >-
      {{ bde_ergebnis.status == 'confirmed'
         and is_state(bde_schalter, bde_ziel)
         and is_state(bde_status, 'confirmed')
         and state_attr(bde_status, 'setting') == 'boost'
         and states[bde_status].context.id == context.id }}
  # Erst hier eine Folgeaktion ergänzen.
```

Ist das Ziel bereits erreicht, endet der Lauf ohne Schaltversuch und ohne
Folgeaktion. Die lokale Prüfung wertet nur die Bestätigung dieses Laufs
aus. Ein zwischenzeitlicher Widerspruch am BDE macht sie ungültig, auch
wenn der Schalter anschließend wieder den Zielwert anzeigt.
Auch eine beschädigte Rückmeldung zu einer benötigten Größe sperrt
die Folgeaktion. Eine spätere gültige Meldung kann den aktuellen Zustand
klären. Sie erneuert die Bestätigung des alten Laufs nicht und ändert
das gespeicherte Auftragsergebnis nicht.

Für Intensivlüftung, Betriebsart, zentralen Sollwert und Eco-Stufe müssen
die erforderlichen Rückmeldungen bis zur Prüfung gültig bleiben. Wenn
in Eco Winter die Rückmeldung zur gespeicherten Stufe 2 abläuft und das
BDE kurz darauf erneut 2 meldet, kann HA die aktuelle Auswahl wieder
anzeigen. Die alte Bestätigung bleibt trotzdem für Folgeaktionen gesperrt,
auch wenn zwischen beiden Ereignissen keine Zeitprüfung lief. Eine
laufende Folge rechtzeitiger, passender Meldungen bleibt gültig.
[Tests der Folgeaktionen](../tests/test_bde_continuation.py) ·
[Tests der Eco-Auswahl](../tests/test_bde_eco_continuation.py)

Falls am Anschluss noch Daten oder ein Verbindungsende warten, kann die
Automation den letzten Zustand ebenfalls nicht als Bestätigung verwenden.
Der [Empfangstest](../tests/test_bde_unread_input.py) prüft diesen Fall
auch vor „Bereits eingestellt“ und vor dem Anlegen des Auftrags.
Bei `aborted` wurde kein Stellbefehl versendet. Bei
`unconfirmed` kann die Änderung wirksam sein. Prüfe dann das BDE und die
Hinweise unter **Einstellungen → Reparaturen**. Auch ein späterer Abgleich
(`reconciled`) bestätigt nur den dann beobachteten Zustand. Lass Fehler die
Sequenz stoppen und richte keine automatische Wiederholung ein.

**Ausschalten der Intensivlüftung.** In 0.19.1
zeigt das Attribut `boost_request` am BDE-Auftragsstatus das ursprüngliche
Ziel (`on` oder `off`). Bei einem neuen Aufruf ohne Änderung entfällt es.
Für den aktuellen Betrieb zählt die Rückmeldung der Anlage. Ist das
Ausschalten abgebrochen oder unbestätigt, prüfe die Intensivlüftung am
BDE und beende sie dort bei Bedarf. Nach einem Neustart kann bereits die
gespeicherte Absicht vorliegen, ohne dass feststeht, ob der Befehl gesendet
wurde. Der Reparaturhinweis bleibt bis zum Abgleich bestehen. Auch bei
abweichender Rückmeldung behält `boost_request` das ursprüngliche Ziel.

**Grenze bei gleichzeitiger Bedienung.** `mode: single` verhindert einen
zweiten Lauf derselben Automation. Andere Automationen und das BDE bleiben
unabhängig bedienbar. Der Kontext kennzeichnet einen HA-Lauf. Mehrere
parallele Aktionen im selben Lauf können ihn teilen. Nutze diesen Abschnitt
deshalb einmal pro Lauf und ohne parallele Schaltzweige. Zwischen der letzten
Prüfung und der Folgeaktion kann jemand die Einstellung erneut ändern.

## Bei übersprungenen Aktionen mit Fehler abbrechen

Die lokale Aktion `proxon_hesp.require_bde_result` prüft den unmittelbar
vorherigen BDE-Schritt desselben HA-Laufs. Rufe sie im selben Skript
mit demselben Bedienelement und dem erwarteten Wert auf. Sie sendet
nichts an die Anlage. Ohne passenden Abschluss bricht die Sequenz mit
einem Fehler ab, auch wenn HA ein nicht verfügbares Bedienelement
stillschweigend übersprungen hat. Lass `continue_on_error` ausgeschaltet.

Angenommen, HA zeigt noch Eco Winter an und hat bereits
eine neuere direkte BDE-Antwort mit Komfort empfangen. Die erneute Wahl
von Eco Winter zählt dann nicht als „Bereits eingestellt“. Ebenso entfällt
die Freigabe für die Folgeaktion, wenn die gespeicherte Eco-Stufe zwischen
den Schritten abweicht und wieder zurückwechselt. Eine spätere eindeutige
Meldung erlaubt einen neuen Aufruf. Der alte Ablauf wird nicht fortgesetzt.

Dieses Beispiel benötigt eine **bereits in Eco Winter laufende** P2 und
beide freigegebenen Auswahlelemente derselben Anlage. Der erste Schritt
prüft Eco Winter über die native Auswahl. Ein tatsächlicher Wechsel aus
Komfort bleibt gesperrt, solange der Erhalt der Heiz- und Kühlfreigaben
ungeklärt ist. Ersetze beide IDs durch die eigenen Entitäten. Die zweite
Aktion zur Auswahl verlangt die **feste** Stufe 2. Die Integration
prüft dafür auch die gespeicherte BDE-Auswahl.

```yaml
mode: single
actions:
  - variables:
      bde_modus: select.proxon_bde_betriebsart
      bde_stufe: select.proxon_bde_eco_luftstufe
  - if:
      - condition: template
        value_template: >-
          {{ config_entry_id(bde_modus) is none
             or config_entry_id(bde_modus) != config_entry_id(bde_stufe) }}
    then:
      - stop: Beide Bedienelemente müssen zur selben P2 gehören.
        error: true
  - action: select.select_option
    target:
      entity_id: "{{ bde_modus }}"
    data:
      option: eco_winter
  - action: proxon_hesp.require_bde_result
    data:
      control: "{{ bde_modus }}"
      expected: eco_winter
  - action: select.select_option
    target:
      entity_id: "{{ bde_stufe }}"
    data:
      option: "2"
  - action: proxon_hesp.require_bde_result
    data:
      control: "{{ bde_stufe }}"
      expected: "2"
    response_variable: bde_ergebnis
  # Erst hier eine Folgeaktion ergänzen.
```

Die Antwort unterscheidet `confirmed` (Änderung bestätigt) und
`unchanged` (bereits erfüllt). Sie nennt auch `setting` und `value`.
Wenn nur eine neue Änderung zählen soll, prüfe vor dem Fortsetzen
`bde_ergebnis.status == 'confirmed'`. Der gewünschte Wert steht im
Feld `expected` als Text. Unterstützt sind `"on"` und `"off"` für
Intensivlüftung, `"comfort"` und `"eco_winter"` für die Betriebsart,
`"1"` bis `"4"` für die Feststufen in beiden Eco-Modi sowie `"20.5"` und `"21.0"` für den zentralen
Sollwert in °C, unabhängig von der Anzeigeeinheit in HA.
Die übersetzte Auswahlliste speichert dafür `target_20_5` oder
`target_21_0`. Beide Schreibweisen ergeben denselben Rückgabewert in °C.

Bei der Intensivlüftung können der Schalter und die Anforderung schon
umspringen, während der Regler noch die vorige Stufe meldet. Auch bei
einem bereits erfüllten Wunsch prüft HA daher vor der Bestätigung und
vor der Folgeaktion den gemeldeten Reglerstatus und beide Stellwerte.
Die Stellwerte müssen gemeinsam in einer vollständigen, aktuellen
Meldung stehen. Bei einem Widerspruch endet der Ablauf. Später eintreffende
Messwerte setzen ihn nicht fort.

Ein Ergebnis lässt sich einmal innerhalb von 30 Sekunden prüfen.
Widersprechende Rückmeldungen, Verbindungswechsel, ein neuer Auftrag,
ein Rechtewechsel oder Neustart verwerfen es. Verwende keine parallelen
Zweige oder Wartezeiten zwischen Bedienung und Prüfung.

In 0.19.1 bleibt der Auftrag an den ursprünglichen
Eintrag der Bedienentität gebunden. Auch sofortiges Aus- und Wiedereinschalten
der Entität in den HA-Einstellungen beendet den alten Ablauf. Bei einem
Aufruf mit Benutzerkonto prüft HA vor jedem weiteren Sendeschritt und
vor der Folgeaktion, ob das Konto aktiv ist und die Entität bedienen darf.
Eine Änderung am Eintrag der Bedienentität oder eine von HA gemeldete
Änderung am beteiligten Konto kann daher auch bei unveränderten Rechten
einen neuen Auftrag erfordern. Änderungen an fremden Konten bleiben
ohne Wirkung. Eine bereits gespeicherte Bestätigung bleibt im Journal.

Wechselt allein die Anzeigeeinheit des zentralen Sollwerts, bleibt der
bereits in °C übernommene Wert gültig. Wird die Entität im selben Schritt
deaktiviert und wieder aktiviert, endet der alte Ablauf auch dann.
[Tests der Bedienrechte](../tests/test_p2_control_registry.py) ·
[Tests der Temperaturanzeige](../tests/test_bde_target_feedback.py)

Beim zentralen Sollwert muss Komfort durchgehend belegt sein. Eine
ungültige Betriebsart oder eine Lücke von mindestens 30 Sekunden bei
den Betriebsartmeldungen verwirft die Bestätigung. Auch wenn danach
Komfort und derselbe Sollwert zurückkehren, endet der bisherige Ablauf.

Bricht Home Assistant den Aufruf beim Speichern der Bestätigung ab,
bleibt die bestätigte Änderung im Auftragsjournal erhalten. Die Prüfung
mit `require_bde_result` gibt in diesem Fall keine Folgeaktion frei.
Prüfe vor einer neuen Bedienung den aktuellen Zustand am BDE.

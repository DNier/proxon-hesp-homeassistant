# Luftstrom und Warmwasser vor der Freigabe prüfen

Die Integration liefert die [Luftstromkarte](../custom_components/proxon_hesp/frontend/proxon-airflow-card.js)
und die [Speicherkarte](../custom_components/proxon_hesp/frontend/proxon-t300-card.js).
Das persönliche Raumklima-Dashboard, Diagramme und die Zuordnung der eigenen
Raumkarten bleiben in Home Assistant.

## Bedienung

Die Karten ordnen die HA-Bedienelemente über Gerät, Integration, Domäne und
Übersetzungsschlüssel zu. Ein Messwert öffnet weiterhin seinen Sensor.
Der Schalter oder das Zahlenfeld daneben kann denselben Schlüssel tragen.
Die Bedienung öffnet den nativen HA-Dialog der zugehörigen Entität.
Ein unbekannter Zustand gilt nie als „Aus“.

Nur ein ausdrücklicher Tipp auf **Auslesen** ruft bei der P2
`read_bde_boost_preset` oder `read_bde_permissions` auf. Öffnen,
Aufklappen und Aktualisieren der Karte lösen keine Abfrage aus.
`hide_controls: true` blendet die Bedienung dieser Karte aus.
Die Bedienrechte verwaltet weiterhin der Integrationseintrag.

## Was als aktuell gilt

| Eingang | Erwartung |
|---|---|
| P2 mit Empfangszeit | Eine abgelaufene oder fehlende Zeit sperrt die Anzeige. Nach einer beobachteten Gateway-Trennung muss der Zeitstempel neuer sein als der letzte gültige Höchstwert. Eine verspätete Meldung setzt diese Grenze nicht zurück. |
| P2 ohne aktivierte Empfangszeit | Die Karte verwendet die Verfügbarkeit der einzelnen Entitäten. Die Integration überwacht den Empfang für jeden Messwert. Ein fehlender T3-Wert lässt die anderen Temperaturen sichtbar. |
| T300 | Bei fehlendem Fühler bleiben unabhängige Werte erhalten. Die Karte lässt das geschätzte Heizende bei fehlender Grundlage, widersprechenden Zuständen oder Ablauf von `valid_until` verschwinden. |
| Home Assistant getrennt | Beide Karten verbergen die aktuellen Werte und stoppen die Bewegung. Das gilt auch bei einem Wechsel der Ansicht, wenn die ausgeblendete Karte die Trennung mitbekommt. Jede Entität braucht danach eine neue HA-Meldung. |
| Entitäts-ID wechselt die Quelle | Beide Karten verwerfen den zwischengespeicherten Wert der bisherigen Quelle. Das gilt auch bei einem Wechsel von einer fremden Integration oder einer zuvor ungewählten Anlage. Sendet HA mit der neuen Zuordnung bereits einen neuen Zustand, ist dieser sofort nutzbar. Andere Messwerte bleiben sichtbar. |
| Entität deaktiviert und erneut aktiviert | Ein alter HA-Zustand bleibt ausgeblendet, bis die Quelle erneut meldet. Das gilt auch für einen per YAML zugeordneten Filter. |
| Unveränderter Wert | Ein altes `last_updated` kann zu einer weiterhin bestätigten Temperatur gehören. Ein gewöhnlicher T300-Fühler hat in der Karte keinen eigenen Zeitstempel für den letzten Abruf. Bei einer lautlos eingefrorenen Oberfläche ist sein Alter daher unbekannt. |
| Doppelte Zuordnung | Bei uneindeutiger automatischer Zuordnung bleibt der Wert offen. Eine ausdrücklich konfigurierte P2-Quelle hat Vorrang. |

Der P2-Empfangsstempel belegt den Gesamtempfang. Er ersetzt keine fehlende
Messung. Nach einer beobachteten Trennung des Gateways gibt auch eine
neue Empfangszeit allein frühere Lüfterwerte oder Warnungen nicht frei.
Das gilt auch für Messwerte, die beim Abbruch gefehlt haben, vorübergehend
doppelt zugeordnet waren oder bereits als nicht verfügbar gemeldet wurden.
Jeder frische Wert erscheint einzeln. Eine zweite Anlage behält ihre Werte.
Ungültige Kalendertage und Uhrzeiten gelten als fehlende Empfangszeit.
Bei einem Verbindungsabbruch, den die Oberfläche nie gesehen hat,
kann sie den Beginn einer neuen Verbindung nicht selbst rekonstruieren.

Bei der T300 kann sich der Sollwert ändern, bevor HA das geschätzte
Heizende aktualisiert. Die Karte verwirft die bisherige Prognose bei
einem Sollwertwechsel oder einem Sprung eines Tankfühlers um mehr als
0,5 K zwischen zwei Messungen. Dasselbe gilt, wenn der Verdichter oder
der Betrieb abschaltet oder wenn Heizstab, Boost oder Abtauung aktiv werden.
Eine Rückstellung allein lässt die alte Endzeit ausgeblendet. Zeigt ein
älterer Relaiszustand noch Stillstand, wartet eine neu eingetroffene
Prognose auf die Bestätigung des laufenden Verdichters. Die Berechnung
bleibt im [Prognosemodell](../custom_components/proxon_hesp/t300_forecast.py).

## Offline nachstellen

Die [Tests der Luftstromkarte](../tests/proxon-airflow-card.test.cjs) und
[Tests des Speichers](../tests/proxon-t300-card.test.cjs) prüfen die Zuordnungen
und die Zustandswechsel. Die [HA-Prüfung](../tests/test_airflow_card_setup.py)
lädt beide Dateien über einen temporären HA-Testserver und kontrolliert die
Registrierung.

```sh
node --test tests/proxon-*.test.cjs
uv run --offline pytest -q tests/test_airflow_card_setup.py
```

Der [Browserprüfer](../tools/check_card_layout.cjs) benötigt lokal verfügbares
Playwright für Node.js und dessen Browser. Diese Werkzeuge gehören nur zur
Entwicklung. Der Prüfer lädt die unveränderten Kartendateien ohne Netzwerk in
eine leere Seite. Die HA-Kartenhülle, der Entitätskatalog und die Messwerte sind
simuliert. Für abweichende lokale Browserpfade werden `CHROMIUM_PATH` und
`WEBKIT_PATH` unterstützt.

```sh
node tools/check_card_layout.cjs --webkit --screenshots
```

Ohne `--webkit` läuft Chromium allein. `--screenshots` speichert ausgewählte
Ansichten unter `output/playwright/` außerhalb der Versionsverwaltung.

- Elf Kombinationen aus Fenster- und Kartenbreite decken schmale Spalten auf
  dem Desktop und Handybreiten ab. Beide Farbschemata werden auf Deutsch mit
  Bewegung und auf Englisch mit reduzierter Bewegung geprüft.
- Pro Kombination folgen laufender Betrieb, erneute Aktivierung einzelner
  Sensoren, Stillstand, fehlende Einzelwerte
  mit Filterwarnung, veraltete Daten, wiederhergestellte Platzhalter,
  HA-Verbindungsverlust, Wiederöffnung mit alten Zustandsobjekten nach einer
  Trennung im Hintergrund, teilweise Rückkehr und vollständige Rückkehr.
  Das ergibt 440 Zustände je Browser mit beiden Karten. Bei der erneuten
  Aktivierung liefert HA zunächst die alten Zustandsobjekte. Bis zur neuen
  Meldung bleiben die Frischlufttemperatur der P2 und der Verdichterstatus
  der T300 unbekannt. Die Heizprognose bleibt ausgeblendet. Unabhängige
  Messwerte wie die Speichertemperatur bleiben sichtbar. Bei der teilweisen
  Rückkehr meldet die P2 zunächst nur Empfang und Zulufttemperatur.
  Gleichzeitig steigt der T300-Sollwert von 49,5 auf 50 °C, während HA
  noch die vorherige Endzeit liefert. Die aufklappbaren Messwerte und
  die zugänglichen Namen der beiden Messstellen vor den Registern werden
  mitgeprüft.
- Der Prüfer vergleicht Klickflächen und sichtbare Textbreiten, Animationen,
  Empfang, Tankstatus und Filterhinweis. Zusätzlich prüft er, ob ein Klick
  die richtige Entitätskennung an den HA-Detaildialog übergibt und ob die
  Zeitgrenzen auch ohne neue Meldung greifen.

Der lokale Durchlauf mit Playwright 1.61.1, Chromium 149 und WebKit 26.5 war
erfolgreich. Die Fenstergrößen simulieren den verfügbaren Platz. Sie belegen
weder eine konkrete iPhone-Version noch die Darstellung mit allen HA-Themes.

## Detaildialoge in der HA-Oberfläche

Der [lokale HA-Test](../tools/check_card_frontend.py) startet eine temporäre
Instanz auf dem eigenen Rechner. P2 und T300 erhalten getrennte simulierte
Datenquellen. Der [Browser](../tools/check_card_frontend.cjs) öffnet bei
beiden Karten die Messwertdetails und schließt sie wieder. Anschließend
benennt der Test T3 und den mittleren Speicherfühler im HA-Entitätsregister
um. Er prüft beide Messwerte und die neuen Ziele der Detaildialoge erneut,
ohne die Seite neu zu laden. Ein Dienstaufruf aus der Oberfläche, ein
P2-Befehl oder ein T300-Schreibversuch lässt den Test fehlschlagen.

Mit lokal installiertem Playwright für Node.js und Chromium sowie den
folgenden im Cache verfügbaren Abhängigkeiten wurde dieser Test geprüft.

```sh
uv run --offline --isolated --no-project --python 3.14 \
  --with 'homeassistant==2026.12.2' --with 'home-assistant-frontend==20261125.5' \
  --with 'modbus-connection[tmodbus]==4.12.8' --with 'tmodbus==1.1.0' \
  --with 'pymodbus==3.13.1' --with 'SQLAlchemy==2.1.9' \
  --with 'fnv-hash-fast==2.0.3' --with 'psutil-home-assistant==0.0.1' \
  python tools/check_card_frontend.py
```

## Offene Abnahme

Mit dem endgültigen Stand auf einer isolierten Kopie die bisherigen
Kartenkonfigurationen, das ausgewählte Gerät und umbenannte Entitäten prüfen.
Die Heizräume und deren Thermostatverweise mit der bisherigen Installation
vergleichen. In der echten HA-Oberfläche die Detaildialoge öffnen und schließen,
ohne Sollwerte zu ändern. Den Verlauf und die gespeicherten
Automationen vor und nach dem Wechsel vergleichen. Die getrennten
[Installations- und Wechseltests](CONTROL_UPGRADE.md#neuinstallation-und-einzelgeräte) prüfen
die Datenquellen in HA unabhängig vom Browser.

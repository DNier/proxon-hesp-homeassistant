# Statusbits mit dem BDE vergleichen

Die drei optionalen Diagnoseentitäten aus 0.12.0b5 heißen im
Entwicklungsstand **Rohwert 0x0208 · Bit 8**, **Rohwert 0x0208 · Bit 9**
und **Rohwert 0x0208 · Bit 28**. Bestehende Entitätskennungen, eigene
Namen und Aktivierungen bleiben erhalten.

Die Entitäten sind bei der Einrichtung deaktiviert. Auf der PROXON-Geräteseite
die gewünschte Entität öffnen und in den Einstellungen aktivieren. HA kann
dabei die Integration neu laden. [Benötigte Aufnahmen vorher sichern](CONTROL_UPGRADE.md).

„Ein“ bedeutet, dass das Bit gesetzt ist. „Aus“ bedeutet, dass es gelöscht ist.
Für eine Heizanforderung, eine Abtauung oder einen Schaltzustand reichen
die Einzelbits nicht aus. Auch die Wörter `00000000` und `FFFFFFFF` zeigen
nur ein Bitmuster. Die [Ereignisaufnahme](DIAGNOSTICS.md#automatische-ereignisaufnahmen)
beobachtet beide Wechsel von Bit 28 unabhängig von den drei Entitäten.

## Belege sammeln

Bei einem ohnehin auftretenden Übergang Uhrzeit, Bitzustand und den genauen
BDE-Schaltzustand notieren. Zusätzlich sind Betriebsart und Verdichterdrehzahl
hilfreich. Widersprüche und Übergänge sind aussagekräftiger als wiederholte
Beobachtungen desselben Zustands. Fotos sind optional. Störungen oder
Abtauvorgänge nicht absichtlich erzwingen. Ein laufender passiver Mitschnitt erleichtert später
den zeitlichen Vergleich.

Die Attribute enthalten Datenpunkt `0x0208`, Telegrammkennung `224000`, Bitnummer,
Rohbytes (`payload_hex`), vollständiges Statuswort (`status_word_hex`) und letzte
gültige Aktualisierung (`last_valid_update`, UTC). Die Nummerierung beginnt bei
Bit 0 des Little-Endian-32-Bit-Werts. Die Rohbytes `1a130090` entsprechen
dem Statuswort `9000131A`. Der Zeitstempel bezeichnet den Empfang.
Das Attribut `interpretation` bleibt auf `unconfirmed`.

Nur Telegramme mit passender Kennung, Länge, reservierten Bytes und Prüfsumme
aktualisieren die Werte. Nach 30 Sekunden ohne gültiges Telegramm oder sofort
bei Verbindungsabbruch sind die Entitäten nicht verfügbar. HA kann dabei Attribute
ausblenden. Fehlende Daten werden nicht als „aus“ ausgegeben.

Unbekannte vollständige Statuswörter werden für diese reine Bitansicht empfangen,
aber nicht zusätzlich als Regler-Luftstufen interpretiert. Die bisherige Liste
bestätigter Luftstufen bleibt unverändert. Dadurch zählen strukturell gültige
Statuswörter jetzt als akzeptierte Telegramme, auch ohne Luftstufenzuordnung.
Die Sensoren senden keine Befehle und eignen sich nicht als bestätigte Grundlage
für automatische Anlagensteuerung. Weitere Ventil-/PTC-Kandidaten bleiben offen.

Der aktuelle [Freigabestand mit Gegenbeispielen](STATUS_EVIDENCE.md) erklärt,
welche Zuordnungen bestätigt, offen oder widerlegt sind.

# PROXON HESP for Home Assistant

PROXON HESP connects a ventilation and heating system to Home Assistant over its
existing HESP bus. It receives local telemetry through a transparent RS485-to-TCP
gateway. The existing system controller and thermostats continue to regulate
the system.

This is an independent community project. [Deutsche Hauptdokumentation](README.md)

**Version 1.0.3 for the P2 with BDE and T300 software 0038.**
It supports separate permissions for heating elements and active cooling,
a boost duration control and optional [T300 clock correction](docs/T300.md#uhr-automatisch-stellen).
Keep the existing entries and export recordings before restarting HA.

Check the [release notes](RELEASE_NOTES.md) for your installed version.

Since 0.17.0, you can add a separately connected **PROXON T300** with software
identifier `0038` as its own configuration entry and device. Home Assistant
polls the Modbus registers every 30 seconds.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./docs/images/proxon-airflow-card.png">
  <img src="./docs/images/proxon-airflow-card-light.png" width="1038" alt="PROXON airflow card showing four colour-coded air paths, temperatures and fan speeds">
</picture>

*Airflow card with simulated readings and controls enabled.*
[View the separate T300 card](#t300-hot-water-tank)

The air paths and component layout are based on Zimmermann's drawing.
[Airflow diagram in the PROXON operating manual (PDF, page 2)](https://www.zimmermann-lueftung.de/fileadmin/user_upload/downloads/20200402-ZIM-Bedienung-PSerie-T300-V02.pdf#page=2).

## Manufacturer information

The HESP profile uses HESP directly and requires no Modbus module, MQTT broker or
cloud service. Zimmermann does not support external HESP analysis. The
[manufacturer information](docs/MANUFACTURER_INFORMATION.md) describes the scope
for the reference P-series generation and the evidence for keeping the BDE
control panel connected.

## Install

Use the stable release for everyday use.

[Home Assistant Marketplace guide](https://www.home-assistant.io/integrations/marketplace/)

Use **Home Assistant 2026.12.0 or later**. The HESP reference
installation is a **PROXON P2** with LT-ZIM V1.6, PTC 4× V1.2 and BDE Comfort.
The community-tested **FWT 2-L** has verified read-only coverage for a subset
of values. Only an offline capture has been analysed for the **FWT 2-R**. Compare your
boards, panel and bus segment with the [compatibility guide](docs/COMPATIBILITY.md).

1. For HESP, configure the gateway for transparent TCP at **19200 baud, 8N1**
   and keep the BDE connected. T300 uses a separate RS485 connection and gateway
   at **19200 baud, 8E1**, with transparent RTU over TCP. Close other clients
   that use the selected gateway's TCP port. Do not run another Modbus master
   on the same T300 bus.
2. Open **Settings → Marketplace**, the built-in successor to HACS since Home
   Assistant 2026.11. Use **Add from link** for this repository and install the
   [latest stable release](https://github.com/DNier/proxon-hesp-homeassistant/releases/latest).
   Restart Home Assistant if requested.
3. Open **Settings → Devices & services → Add integration → PROXON HESP**.
   Choose the heat pump or hot water tank under **Device**, then enter the
   gateway host, TCP port (default `4196`) and name.
   HESP starts in passive mode. Add a T300 on its own or as a separate entry
   with its confirmed Modbus unit ID (default **20**). Setup reads known
   registers at the configured gateway without scanning the network.
   Software `0038` and the unit ID alone cannot uniquely identify the tank.

**Enable P2 controls.** Open **Configure** on the HESP entry and select
**P2 reference BDE display** and **Configure BDE controls**. All six
permissions default to off.
Review automations before granting access.
Selecting the reference display alone can make the clock sync button
available again. Changing the gateway host or port clears the P2 selection,
its control permissions, automatic reads and both automatic clock settings.

**Automatically read permissions and the intensive ventilation preset**
is a separate option in the BDE controls. It keeps heating element and
cooling permissions visible and shows the preset duration in Comfort
even when boost is off. Automatic reads default to off and grant no
additional write permissions.

Since 0.19.0, administrators with the P2 reference option selected can
use `proxon_hesp.get_p2_receive_timing` to
[check reception passively](docs/DIAGNOSTICS.md#empfangszeiten-der-p2).
Version 0.19.1 adds two optional comparisons.
`observe_readiness` measures local delays for 15 seconds.
`observe_boost_sequence` also compares [consecutive windows for intensive
ventilation](docs/DIAGNOSTICS.md#vier-zeitfenster-für-die-intensivlüftung)
over 45 seconds. Both use the existing stream without sending device requests.

**Before upgrading or rolling back**, pause affected automations and resolve
[pending commands](#if-a-change-remains-unconfirmed). Finish P2 recordings and
export the diagnostics. Stop a T300 recording with
`proxon_hesp.stop_t300_acquisition`. After a file error, export the in-memory
receipts with [`proxon_hesp.read_t300_acquisition`](docs/T300.md#begrenzte-registerdiagnose)
before reloading. [Verify the backup](docs/CONTROL_UPGRADE.md#vor-dem-neuladen)
of T300 files, HA configuration, history and current command journals.
Keep the latest journals for both devices when rolling back.

Updates appear under **Settings → Updates**. Keep the existing entries
and restart Home Assistant after updating the integration. Compare
[devices, permissions, counters and history](docs/CONTROL_UPGRADE.md#nach-jedem-wechsel)
before resuming automations.

**Rolling back to 0.24.0.** Use the [0.24.0 pre-release](https://github.com/DNier/proxon-hesp-homeassistant/releases/tag/v0.24.0)
to replace the integration code. Keep the current configuration, database,
recordings, journals and markers. An older backup can hide a pending command.
Keep any read lock in place. Check the original entity IDs, device counters,
both clock options and the last confirmed settings before resuming automations.
If someone used the BDE, respect their selection. Never retry a command
with an uncertain outcome.

**Upgrading to 0.22.0.** The existing Eco permission now covers both Eco
modes and four fixed levels. Review relative commands and summer automations.
Keep the journal and its marker. Earlier versions cannot read a last Eco
operation involving level 1 or 4.

**Rolling back from 0.21.0.** Earlier versions cannot read a P2 journal
whose last command concerns heating elements. Preserve the journal and
use a compatible version to resolve any outstanding command.

**Upgrading from 0.19.0 to 0.19.1.** The timing check still accepts
`config_entry_id` alone. Before [rolling back to 0.19.0](docs/CONTROL_UPGRADE.md#zurück-auf-0190),
remove `observe_readiness` and `observe_boost_sequence` even when set to
`false`. Disable any evaluation of the `readiness` response. Fully reload
open dashboards after each change.

**Upgrading from 0.18.1 to 0.19.x.** Review automations that change P2 mode
or set the T300 clock minute. [Rolling back to 0.18.1](docs/CONTROL_UPGRADE.md#rückweg-vorbereiten)
can reactivate previous permissions for these actions. First revoke the
**Operating mode (change on the BDE only)** permission and turn off both
P2 clock automations.
Version 0.18.1 lacks the P2 interlocks for unresolved commands.

**Older T300 installations.** Once the journal records a fractional D01
starting or target value, 0.17.2b16 can no longer load the T300 entry.
Keep the journal and use a version that supports tenths.

<a name="bounded-bde-operating-display-0160"></a>

## Features and boundaries

For the HESP profile:

- Read temperatures, fan levels, rotational speeds, filter life and operating
  hours. **Compressor running** describes rotation. The optional
  [BDE operating display](docs/BDE_DISPLAY_EVIDENCE.md) reports **Heating** or
  **Blank operating field** for specific verified Eco Winter conditions. The
  **P2 reference BDE display** integration option enables the upper green LED
  interpretation, additional heating and controller fan-level contexts, and
  one cooling context on the reference P2.
- With **P2 reference BDE display** enabled, diagnostics show recent
  [panel replies](docs/BDE_READBACKS.md) for mode, central target, reported
  level, requested level, stored Eco level, boost and preset. Exporting
  diagnostics sends no queries.
- On the reference P2, **Intensive ventilation active** shows the requested
  and reported levels when both are available, even without control permission.
  The [timer](docs/BDE_CONTROLS_UI.md#intensive-ventilation-timer) separates
  the last preset readback from the duration verified at start. Estimates
  require a confirmed HA start and continuous feedback.
- Version 0.19.0 adds two optional P2 sensors for the
  [stored Eco choice and fan levels](docs/BDE_READBACKS.md#p2-fan-level-readbacks).
  A difference between request and controller is displayed without any
  automatic adjustment.
- [P2 controls](docs/P2_CONTROL.md) support all five modes, a central
  18–30 °C target, [fixed Eco levels 1–4](docs/BDE_ECO.md) and
  [boost with a preset and estimated remaining time](docs/BDE_BOOST.md).
  Home Assistant automations can schedule levels in either Eco mode.
  A standalone mode change reads back only the mode. **Change operating
  mode** also compares stored permissions when you include a heating or
  cooling choice. HA only writes explicitly requested settings.
  Review the field evidence before enabling controls.
- Optionally compare T3 with an independent outdoor temperature sensor selected
  in the HESP options. Enable **Fresh air deviation** on the device. Only
  fresh readings with a running supply fan count towards the comparison.
- Capture [diagnostic recordings](docs/DIAGNOSTICS.md) over the existing
  connection or monitor [heating rooms](docs/ROOMS.md) with existing HA entities.
- Align the [device clock](docs/CLOCK_SYNC.md) on the confirmed P2 configuration
  with the optional button. Two independent switches cover daylight saving
  changes and recovery after extended reception gaps. Both default to off.
  First enable the recovery switch in the entity registry if needed.
  Enabling the daylight saving switch can also correct the clock immediately.
  Automated button calls only qualify during the verified DST adjustment window.
  A one-minute difference can be due to sampling time. Even manual
  correction leaves the P2 clock unchanged in that case.

The T300 starts read-only with **18 entities**. Nine are enabled by default.
Eight diagnostics and the heating end estimate are disabled by default.
**Additional readings** shows the heater setpoint (D01), display
standby delay (D03), Legionella setting (D04) and PV priority (D05).
The optional **Settings changed after a reading gap** diagnostic compares
seven settings after a gap of at least five minutes. It never writes to the
tank.
[Register details (German)](docs/T300_REGISTER_MATRIX.md).

**T300 controls (software 0038).** Open **Configure** on the T300 entry. Select
individual [functions](docs/T300.md#t300-bedienen-oder-prüfen) under
**Allowed settings** or enable **Grant all**. Review and
confirm the selection. It also applies to automations. For read-only access,
leave the list empty and **Grant all** off. The clock is excluded.
Controls, automatic reconnection and either clock check enable additional
readings. To return to standard readings only, clear the list and turn off
**Grant all**, reconnection, both clock checks and **Additional readings**.
Saving may reload the entry and trigger regular readings.
Changes on the tank require write permission **F17**.
The integration never enables F17 itself. Four switches control
operation, BOOST, Legionella mode and PV priority.
Three number fields set the water target (Menu B), heater target (D01) and
display standby delay (D03). Both targets support 0.1 °C steps. Reconnection
for reads is a separate option. Writes are never replayed.

Both the selection and confirmation screens show provisional input limits
for the heater target (D01, 20–70 °C) and display standby delay
(D03, 1–300 minutes), including when you select **Grant all**.
These limits still need verification on the tank.

Updates preserve existing grants for these seven settings. The card works with read access alone.
The old minute-only action is retired. With **Additional readings**,
`proxon_hesp.read_t300_clock` reads the date and time on demand. A tank
running 0038 returned all seven values in a single block. Under **Configure**,
enable **Check clock after a reading gap** or **Check clock at daylight saving changes**
independently. Either [check](docs/T300.md#uhr-automatisch-prüfen) enables
additional readings. Two optional sensors show
the last reliable [clock comparison](docs/T300.md#t300-uhr-mit-home-assistant-vergleichen)
since the entry was loaded. An administrator can separately
[correct the hour and minute](docs/T300.md#t300-uhr-auf-ha-zeit-stellen)
with `proxon_hesp.sync_t300_clock` when the date and weekday match.
The hour write and the combined write still need verification on a physical
tank. Automatic checks stay read-only.
The [individual grants](docs/T300_CONTROL_QUALIFICATION.md) have been tested
offline. Verification of this selection on a physical tank is pending.
See [control and acceptance limits](docs/T300_WRITE_ACCEPTANCE.md).
[Details and limits (German)](docs/T300.md)

### When controls are locked

A **Read only** lock on the P2 card means Home Assistant has a
current reading but temporarily blocks changes. For example, **Comfort**
stays visible in history while a valve position is unclear. If the
connection drops or the reading expires, the value becomes **unavailable**.

### If a change remains unconfirmed

Check the current value on the device. Do not repeat an unresolved command.
Reconciliation establishes the current state. The original command's
outcome may remain unknown.

- **P2.** Under **Panel command status**, **Aborted before changing the setting**
  means HA attempted no write. It may have sent read requests.
  If this happens when stopping intensive ventilation, check whether it is
  still running on the panel. Stop it there if needed.
  **Effect uncertain** means the command may have reached the panel.
  Controls and clock sync remain locked until resolved, even after a restart.
  Wait for consistent readings and check **Settings → System → Repairs**.
  [Recovering a P2 command](docs/BDE_CONTROLS_UI.md#recovering-an-interrupted-operation-019-development)
- **T300.** For one of the seven settings, use
  `proxon_hesp.reconcile_t300_command` with the operation ID from diagnostics
  and the current value on the tank display. With **Additional readings** without control
  permissions the [read-only check](docs/T300.md#offene-aufträge-im-leseprofil-klären)
  waits for the next regular poll. With control permissions it reads the
  value separately.

### Other changes in 0.19.1

- The boost switch shows the preset, duration at start and estimated
  minutes remaining when known, even with both timer sensors disabled.

- In Eco winter, [Fan level comparison](docs/BDE_CONTROLS_UI.md#when-each-entity-is-available)
  also shows whether the requested level and the controller level each match
  the confirmed selection.
- With **Additional readings**, the optional T300 sensor **Last clock check** also shows
  failed attempts and flags a device clock that advanced too little or too far.
  Both clock readings keep the time of the last valid comparison.
- When you re-enable an entity, both device cards wait for a new report
  from that entity. Independent readings remain visible.
- After a file error, T300 receipts remain available when reloading the same
  entry with the same connection in the running HA process. Export them before
  restarting HA, switching devices or removing the entry.

### Optional heat recovery estimate

For the reference P2, **Heat recovery (estimate)** uses the exhaust-side
temperature drop across the heat exchanger. Turn on **P2 reference BDE display**
in the integration options, then enable the sensor on the PROXON device page.
It is disabled by default.

The sensor uses the existing HESP stream. After startup or an operating
transition, it waits for 60 seconds of valid, stable conditions. It is
unavailable with bypass or defrost on, with unsuitable air temperatures or fan
speeds, or when a required reading is missing. The percentage describes
temperature recovery. Recovered thermal power and heat-pump COP require
separate measurements. [Calculation and validation rules](docs/DATA_POINTS.md#heat-recovery-estimate)

## Airflow dashboard card

Edit a dashboard and select **Add card → PROXON Airflow**. The integration
includes the card and detects the entities for a single system automatically.
For multiple systems, select the device in the card editor.

The diagram shows the four air paths and available measurements. Reported speed
drives the fan animation and highlights the compressor while it runs. The
compressor appears neutral at 0 rpm.

The card uses Zimmermann's heating diagram labels. The evaporator (T6) sits
on the exhaust side and the condenser (T10) on the supply side. The two
coils swap thermal roles during active cooling on units with this option.

While the compressor and corresponding fan are running, the card compares
each coil temperature with the air immediately upstream (T5 and T12,
respectively). Red indicates a warmer coil and blue a cooler coil. The coil
stays neutral when the difference is 1 °C or less or when a reading is missing
or stale.

When the shared filter timer reaches 0 days, the card marks both filters and
shows **Filter replacement due**. The filters stay neutral if the timer is
unavailable. These indicators use the existing PROXON entities.

Enable **Show switching states** (`show_switch_states: true`) to see the BDE
LED, compressor, defrost valve and reversing valve below the P2 diagram.
This option is off by default. **≈** marks an inferred LED state.
Missing or stale readings appear as **–**. The card hides unassigned entities.

Select a measurement to open its entity details. Enable **Gateway connection**
and **Last valid data received** on the PROXON device to show confirmed reception
status.

With [P2 controls enabled](docs/P2_CONTROL.md), tap **Operating mode** or
**Room setpoint** below the diagram to open the corresponding Home Assistant
dialog. Comfort offers **Boost ventilation**. Eco winter and Eco summer
offer fixed levels 1 to 4. The controller may run at a different level.
**More settings** shows the duration and the heating and cooling permissions
that apply to the current mode. Selecting a mode leaves the permissions alone.

Opening the card sends no commands. Tap **Read from panel** to retrieve a
missing duration or permission, then tap the value to edit it in Home Assistant.
Select **Hide controls** (`hide_controls: true`) for a display-only card.

With a single system, YAML only needs `type: custom:proxon-airflow-card`.
Optional settings are `name`, `device_id`, `max_age_seconds` (1–30 seconds,
default 30) and per-reading overrides under `entities`, such as
`outside_temperature` for fresh air or `filter_days` for the shared filter
timer. If you previously added a local copy,
check whether other cards still need its resource. When switching, remove
the old dashboard resource and refresh the dashboard.

## T300 hot water tank

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./docs/images/proxon-t300-card.png">
  <img src="./docs/images/proxon-t300-card-light.png" width="592" alt="T300 with estimated heating end at 18:25, tank temperatures, setpoints and switch states">
</picture>

*Simulated readings in the German interface. The tank target in the centre
comes from Menu B. The D01 value on the lower left is the heater target.*

In the dashboard, choose **Add card** and search for **PROXON T300**.
For one tank, `type: custom:proxon-t300-card` is enough. Select the device
if you have several tanks. The card uses existing Home Assistant entities.
Tap any reading to open its details. Missing readings show a dash.
With [control permissions](docs/T300.md#t300-bedienen-oder-prüfen), tap
**Water setpoint**, **Operation** or **Boost** below the diagram to open
the corresponding Home Assistant dialog. **More settings** holds the heater
setpoint, PV priority, Legionella protection and display standby. Only configured
controls appear. Use `hide_controls: true` to hide them on this card without
changing permissions for other cards or automations.

Enable **Water heating end (estimate)** on the T300 device to see an
approximate compressor stop time on the card. The estimate appears during
the final part of a stable heating cycle with software 0038 and a tank
target of 48–50 °C. Water use can shift the end time considerably.
[Method and limitations (German)](docs/T300_FORECAST.md)

Add the airflow and tank cards separately so you can edit and move each one.
For a [three-column section](docs/T300.md#dashboard), give the airflow card
24 grid units and the tank card 12. On phones the tank appears below the
airflow card. Each card supports an optional `device_id` and `name`.

## Community discussion

Use [GitHub Discussions](https://github.com/DNier/proxon-hesp-homeassistant/discussions)
or the [Home Assistant forum topic](https://community.home-assistant.io/t/proxon-p-series-via-hesp-local-integration-without-a-modbus-module-testers-and-contributors-welcome/1026553)
for questions and ideas. Use the [issue forms](https://github.com/DNier/proxon-hesp-homeassistant/issues/new/choose)
for bugs and compatibility reports. Keep full diagnostic exports, recordings
and photos private. Share a small sanitized excerpt if it helps explain a
report. Report suspected vulnerabilities [privately](SECURITY.md).

## Alternative PROXON integration

Proxon Control by Olf1337 connects compatible units to Home Assistant through
the same network interface as the Proxon Control app.
[Proxon Control on GitHub](https://github.com/Olf1337/ha-proxon-control).

## Documentation and contributing

The maintained [user guides](README.md#dokumentation) and [release notes](RELEASE_NOTES.md)
are in German. The Home Assistant UI supports German and English.

- [Development and contribution guide](CONTRIBUTING.md) · [Code of Conduct](CODE_OF_CONDUCT.md)
- [Data points and validation boundaries](docs/DATA_POINTS.md)
- [Offline capture analysis](docs/OFFLINE_ANALYSIS.md)
- [Control evidence](docs/CONTROL_EVIDENCE.md)
- [Checksum derivation](docs/CHECKSUM_ALGORITHM.md)

[MIT license for project code](LICENSE) · [Protocol attribution and rights](NOTICE.md)

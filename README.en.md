# PROXON HESP for Home Assistant

PROXON HESP connects a ventilation and heating system to Home Assistant over its
existing HESP bus. It receives local telemetry through a transparent RS485-to-TCP
gateway. The existing system controller and thermostats continue to regulate
the system.

This is an independent community project. [Deutsche Hauptdokumentation](README.md)

**Version scope.** This guide describes the **0.19.0 pre-release**.
Check the [release notes](RELEASE_NOTES.md) for your installed version.

Version 0.17.0 also supports a separately connected **PROXON T300** with software
identifier `0038` as its own configuration entry and device. This explicitly
selected profile polls Modbus registers every 30 seconds.

> On one installation the **T300 control panel stopped responding on
> several occasions**, including with the read-only seven-block profile.
> The cause remains unresolved. Before setup, read the
> [observations and when to stop polling (German)](docs/T300.md#zeitweiser-bedienausfall).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./docs/images/proxon-airflow-card.png">
  <img src="./docs/images/proxon-airflow-card-light.png" width="1038" alt="PROXON airflow card showing four colour-coded air paths, temperatures and fan speeds">
</picture>

*Airflow card with simulated readings.* [View the separate T300 card](#t300-hot-water-tank)

The air paths and component layout are based on Zimmermann's drawing.
[Airflow diagram in the PROXON operating manual (PDF, page 2)](https://www.zimmermann-lueftung.de/fileadmin/user_upload/downloads/20200402-ZIM-Bedienung-PSerie-T300-V02.pdf#page=2).

## Manufacturer information

The HESP profile uses HESP directly and requires no Modbus module, MQTT broker or
cloud service. Zimmermann does not support external HESP analysis. The
[manufacturer information](docs/MANUFACTURER_INFORMATION.md) describes the scope
for the reference P-series generation and the evidence for keeping the BDE
control panel connected.

## Install

Use the stable release for everyday use. The
[0.18.1 pre-release](https://github.com/DNier/proxon-hesp-homeassistant/releases/tag/v0.18.1)
allows authorised mode changes between Comfort and Eco winter. It predates the
[interlocks for unresolved P2 actions](docs/CONTROL_UPGRADE.md#rückweg-vorbereiten).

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
   Enter the gateway host, TCP port (default `4196`), name and documented profile.
   Add T300 as another entry with the T300 profile and the confirmed Modbus unit
   ID (default **20**). Keep the existing HESP entry.

Before an update, [back up recordings, journals and history](docs/CONTROL_UPGRADE.md) and consult the
[upgrade instructions](docs/GETTING_STARTED.md#updates-und-bestehende-installationen).
Updates appear under **Settings → Updates**. Restart Home Assistant after an
integration update and keep the existing integration entry.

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
  level, requested level, stored Eco level, boost and preset. No polling is added.
- The optional [intensive ventilation timer](docs/BDE_CONTROLS_UI.md#intensive-ventilation-timer)
  separates the latest preset from the duration verified at start. An
  estimate requires a confirmed HA start and continuous feedback.
- The development build adds two optional P2 sensors for the
  [stored Eco choice and fan levels](docs/BDE_READBACKS.md#p2-fan-level-readbacks).
  A difference between request and controller is displayed without any
  automatic adjustment.
- [Experimental P2 controls](docs/BDE_CONTROLS_UI.md) have four independent
  permissions. HA blocks mode changes, including those from automations.
  It is unclear whether heating element and active cooling permissions persist
  across a mode change. Change mode on the BDE and check both permissions there.
  Select **fixed level 2 or 3** in Eco winter, or use Comfort to adjust the central **target
  to 20.5 or 21.0 °C** and switch **intensive ventilation** with a preset
  duration of 30 minutes. All four are off by default and require a stopped
  compressor. Granting access starts no queries. The Home Assistant control
  path has been tested offline only. If a change is
  [unconfirmed](docs/BDE_CONTROLS_UI.md#recovering-an-interrupted-operation-019-development),
  check the BDE before taking further action. Do not repeat the command.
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

The default T300 profile **Basic** starts read-only with **18 entities**. Nine are enabled by default.
Eight diagnostics and the heating end estimate are disabled by default.
**Extended** also shows the heater setpoint (D01), display
standby delay (D03), Legionella setting (D04) and PV priority (D05).
The optional **Settings changed after a reading gap** diagnostic compares
seven settings after a gap of at least five minutes. It never writes to the
tank.
[Register details (German)](docs/T300_REGISTER_MATRIX.md).

**T300 controls (software 0038).** Under **Configure → Extended**, choose individual
[settings](docs/T300.md#t300-bedienen-oder-prüfen) or **Grant all**. Review and
confirm the selection. It also applies to automations. Each change requires
write permission **F17** on the tank. Four switches control
operation, BOOST, Legionella mode and PV priority.
Three number fields set the water target (Menu B), heater target (D01) and
display standby delay (D03). Both targets support 0.1 °C steps. Reconnection
for reads is a separate option. Writes are never replayed.

Updates preserve existing grants for these seven settings. The card works with read access alone.
The old minute-only action is retired. Two optional Extended sensors show
the last reliable [manual clock comparison](docs/T300.md#t300-uhr-mit-home-assistant-vergleichen)
since the entry was loaded. The T300 clock cannot be set from HA.
The [individual grants](docs/T300_CONTROL_QUALIFICATION.md) have been tested
offline. Verification of this selection on a physical tank is pending.
Once the journal records a fractional D01 starting or target value, 0.17.2b16
can no longer load the T300 entry. Keep the journal and use a version
that supports tenths.
See [control and acceptance limits](docs/T300_WRITE_ACCEPTANCE.md). Setup
validates the chosen profile at the supplied endpoint without scanning the
network. Software `0038` and the unit ID alone cannot uniquely identify the tank.
[Details and limits (German)](docs/T300.md)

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
status. The card reads Home Assistant states and sends no commands to the system.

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
When the corresponding binary sensors are present, the footer shows the
saved Legionella protection and Boost settings. These settings alone do
not indicate whether a heating cycle is running or has completed.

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

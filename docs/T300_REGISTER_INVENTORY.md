# T300 register inventory and validation boundaries

This inventory covers the explicitly selected `t300_v38_modbus` profile with
software identifier `0038`. It separates the 17 fields implemented in 0.17.0
from additional source candidates and screen labels without an established
register. It is a research reference, not an extension of the production poll
or a list of supported controls. [User setup guide](T300.md)

The [reference profile matrix (German)](T300_REGISTER_MATRIX.md) documents the
22 words in the seven-block plan. Version 0.17.2b9 exposes four additional
settings from those blocks. The original 17 single-register requests are
unchanged in the standard profile.

Addresses in the direct-access tables below are **decimal, zero-based addresses
in the direct T300 Modbus namespace**. `FC03` reads holding registers; `FC04` reads input registers.
The address alone is insufficient: FC03/25 and FC04/25 are different fields.
The upstream register-list document uses one-based numbers; the upstream Python
and ESPHome definitions already use zero-based addresses. The upstream Python
README reverses the function-code names in its general register-range paragraph;
the executable definitions and Modbus function semantics take precedence.
[Z] [ZR] [S]

## Sources and status

The short references in each row resolve to pinned source revisions:

- **[I]**: this integration's 0.17.0 read plan and decoder, commit
  `6cc17760fdf3e041977466f85a8fc33b621c2feb`.
- **[Z] / [ZR]**: direct T300 Python implementation / register notes,
  `zathras777/t300`, commit `d24b5c1aa241a7b3d5f0acadceb9023ab4309aa8`.
- **[S] / [SR]**: ESPHome implementation / accompanying report,
  `steuerlexi/proxon-t300-esphome`, commit
  `074af63b6e975bf26c7a71a1c0127bb3b06e6e6d`.
- **[O]**: FWT/Nabto comparison implementation, commit
  `12e49e0475db4f996c1d7810ad872944c54e22a7`. Its object/address pairs are
  **not** direct T300 Modbus addresses.
- **[M]**: manufacturer manual, dated 2019, T300 menu and system-information
  sections. This identifies menu meanings, not a Modbus mapping; it is a dated
  manufacturer document rather than a Git-pinned register source.

| Status | Meaning |
| --- | --- |
| `current17` | Implemented by the released read plan. This does not certify every screen label, physical actuator, or firmware variant. |
| `reference` | Exposed as a read-only setting in the seven-block profile for software 0038. See the device observations and limits below. |
| `foreign` | A pinned direct-access source provides a candidate; it is outside the released read plan and still needs device-specific validation. |
| `unmapped` | A screen/menu field is included in the inventory, but no direct register assignment is established by the reviewed sources. A label alone is not an address. |
| `conflict` | Sources disagree on meaning, scaling, units or namespace, or reuse one address for different labels. Preserve raw words until resolved. |

The screen-label inventory deliberately contains no household readings, original
images, timestamps or equipment identifiers. Variant-specific labels below are
comparison targets, not a claim that every T300 exposes the same screens.

## Acquisition coverage is not inventory completeness

The 0.17.1 core plan covers 17 unique FC/address identities. Selecting all eight
additional acquisition groups records 15 more, for **32 unique registers**.
The source-completeness correction expands this inventory from 45 to **66 unique
direct FC/address pairs**, matching the reviewed pinned direct Python/register
sources including the seven clock words. Repeated clock rows and the conflicting
T14/P14 rows count once. This is source coverage, not evidence that all registers
exist or mean the same thing on software `0038`.

**34 of those 66 identities are outside the 0.17.1 acquisition plan.** They include
21 installer settings initially omitted from this inventory, six D-menu settings,
four PV settings, input 23, input 48 and alternate target input 79. Unmapped
screen fields add further open questions. A long capture of the selected subset
cannot provide retrospective observations of registers it never read. Static
menu comparisons and the missing candidate-read coverage must be completed
separately before claiming complete device coverage. The 0.17.2b2 extension
adds ten explicit groups for those 34 missing identities, with hourly static
settings and one- to five-minute dynamic samples. Selecting them changes only
the next explicitly started acquisition; it does not extend an existing capture
or promote any source candidate to a supported entity.

## Released fields: 17 entities

Nine register-backed entities are enabled and eight diagnostic entities are
disabled by default. The separate [heating end estimate](T300_FORECAST.md) is
a calculated, disabled-by-default sensor with no register of its own.
`on` and `diag/off` below describe entity defaults, not device operating states.
Let `w` be a validated unsigned 16-bit response word. Current boolean fields
accept only `0` and `1`; invalid values remain unavailable. For ordinary values,
the current decoder treats `0xFFFE` and `0xFFFF` as invalid. Software must match
the selected profile. A failed poll makes the entities unavailable until a
complete successful poll. [I]

| Screen/menu label | Entity key / default | FC / address | Current interpretation | Status / source | Evidence still needed for a screen or physical claim |
| --- | --- | --- | --- | --- | --- |
| T20, Behälter unten | `tank_bottom` / on | 04 / 13 | `(w - 1000) / 10` °C | `current17` [I] [Z] [S] | Compare specifically with the lower tank sensor, including display precision. |
| T21, Behälter Mitte | `tank_middle` / on | 04 / 14 | `(w - 1000) / 10` °C | `current17` [I] [Z] [S] | Compare with the middle sensor; identify main-screen source separately. |
| B, Temperatur | `target_temperature` / on | 03 / 0 | `w / 10` °C, configured target | `current17` [I] [ZR] [S] | Menu B confirmed 50.0 → 50.1 → 50.0 °C. PV and BOOST targets may differ. |
| T5, Vorverdampfer | `temp_before_evaporator` / diag/off | 04 / 11 | `(w - 1000) / 10` °C | `current17` [I] [Z] [S] | Same-device system-information comparison. |
| T6, Verdampfer | `temp_evaporator` / diag/off | 04 / 12 | `(w - 1000) / 10` °C | `current17` [I] [Z] [S] | Same-device system-information comparison. |
| T13, Kompressor | `temp_compressor` / diag/off | 04 / 15 | `(w - 1000) / 10` °C | `current17` [I] [Z] [S] | Compare sensor label; temperature is not compressor runtime or power. |
| T11, Sauggas | `temp_suction` / diag/off | 04 / 16 | `(w - 1000) / 10` °C | `current17` [I] [Z] [S] | Same-device system-information comparison. |
| E14, Lüfterwert | `fan_percent` / diag/off | 04 / 38 | `w` %, range 0–100 | `current17` [I] [Z] [S] | The panel showed 30% at raw 30. ESPHome uses rpm. No independent rpm measurement is available. |
| Software | `software` / diag/off | 04 / 81 | Decimal four-digit identifier `0038` | `current17` [I] [Z] | Match the device software screen; this is not a unique hardware ID. |
| R2, Kompressor | `compressor_relay` / on | 04 / 24 | Reported relay, `0/1` | `current17` [I] [Z] [S] | Compare both reported states; electrical operation needs its own measurement. |
| R3, Extra / Solarpumpe | `auxiliary_pump_relay` / diag/off | 04 / 25 | Reported auxiliary relay, `0/1` | `current17`; role conflict [I] [Z] [S] [M] | Identify installed R3 role; sources also call it supplementary heating. |
| R4, E-Heizstab | `heat_rod_relay` / on | 04 / 26 | Reported relay, `0/1` | `current17` [I] [Z] [S] | Compare system information; distinguish from configured BOOST. |
| R5, Ventilator | `fan_relay` / on | 04 / 27 | Reported relay, `0/1` | `current17` [I] [Z] [S] | Compare reported states; this is not a measured fan speed. |
| R6, Abtau | `defrost_relay` / on | 04 / 28 | Reported relay, `0/1` | `current17` [I] [Z] [S] | Compare a naturally observed state transition; keep separate from S6. |
| A, T300 An/Aus | `operation_enabled` / on | 03 / 2 | Stored operating permission, `0/1` | `current17` [I] [Z] [S] | Menu A confirmed On → Off → On. Permission alone does not establish a running load. |
| C, Heizstab / BOOST | `boost_configured` / on | 03 / 1 | Stored BOOST selection, `0/1` | `current17` [I] [Z] [S] | Menu C confirmed Off → On → Off. R4 reports the relay separately. |
| F17, Modbus-Schreibfreigabe | `modbus_write_enabled` / diag/off | 03 / 39 | Reported write-permission setting, `0/1` | `current17` [I] [Z] | Compare installer setting without changing it. This integration does not write it. |

The temperature formula is the current profile's decoding rule. The ESPHome
source also contains a conditional temperature-offset fallback; that is not
evidence for automatically switching encodings on another firmware. [I] [S]

## Additional system-information and main-screen fields

`—` means **no established direct read address**, not a zero-valued register.
For unmapped rows, the source column names the reviewed references that do not
provide the required assignment. It must not be read as positive mapping evidence.

| Screen label / question | FC / address candidate | Interpretation / unit | Status / source | Required next evidence |
| --- | --- | --- | --- | --- |
| Main-screen water temperature | —; compare existing 04/13 and 04/14 | °C; sensor choice and rounding unresolved | `unmapped` [M] [Z] | Bracket one displayed main-screen value with both cached tank values; do not equate it with menu B. |
| T9, Extra | 04 / 17 | Candidate `(w - 1000) / 10` °C | `foreign` [Z]; presence caution [SR] | Establish that the auxiliary sensor exists and compare its displayed label; preserve disconnected/invalid words. |
| PVT9 | — | Screen label; meaning and unit unresolved | `unmapped` [Z] [S] | Establish the exact screen meaning and a direct-access source before choosing an address. Do not equate it with T9 by name alone. |
| Hitze / Kälte | — | Screen values; physical quantity, unit and encoding unknown | `unmapped` [Z] [S] | Establish exact labels, units and operating context before choosing boolean or numeric interpretations. |
| PV_Eheiz | — | PV heater indication; input, permission and output not separated | `unmapped` [Z] [S] | Establish whether it is an input/status or configured threshold; compare D05 and R4 independently. |
| PV_WP | — | PV heat-pump indication; input, permission and output not separated | `unmapped` [Z] [S] | Establish meaning and unit; a PV configuration voltage is not automatically this live field. |
| T14 | 04 / 29 | Source candidate `(w - 1000) / 10` °C | `conflict` [Z] | The source assigns the same address and transform to P14. Compare exact labels and units before assigning either interpretation. |
| P14 | 04 / 29 | Same raw candidate as T14; pressure unit/scale unresolved | `conflict` [Z] | Do not create two independently interpreted values from this one word. Require a matching pressure display and scaling evidence. |
| P19 | 04 / 19 | Source uses `w / 10`; physical unit unresolved | `foreign` [Z] | Match the displayed pressure/value and unit; do not infer Pa or bar from the name. |
| E18 | 04 / 22 | Raw integer in Python; another table calls it an additional sensor | `conflict` [Z] [ZR] [SR] | Compare the E18 screen and unit before applying a temperature or valve-position conversion. |
| Unassigned input 23, upstream `Heat E` | 04 / 23 | Upstream descriptions suggest a temperature-like heater value | `conflict` [ZR] [S] | Establish a corresponding display first; this is not an established energy, power, runtime or R4 status value. |
| Alternate B target | 04 / 79 | Candidate `w / 10` °C | `foreign` [Z] | Compare simultaneously with menu B and current 03/0; equality in one state does not establish a permanent alias. |
| S2, Komp. | — | Display counter; unit/reset unknown | `unmapped` [Z] [ZR] | Obtain a direct T300 address and observe increments across a normal compressor cycle; do not import a FWT object offset. |
| S3, Extra | — | Display counter; unit/reset unknown | `unmapped` [Z] [ZR] | First establish what R3 controls, then obtain a direct counter mapping. |
| S4, E-Heiz | 04 / 48, source `HeatE` only | Source tenths-of-hours hypothesis; S4 association not established | `foreign` [Z] | Compare S4 plus word 48 and establish word width, increment and reset. An adjacent word may belong to a wider counter on another interface. |
| S5, Vent. | — | Display counter; unit/reset unknown | `unmapped` [Z] [ZR] | Obtain direct mapping and observe increments; no runtime entity from a label alone. |
| S6, Abtau | 04 / 65 | Raw integer candidate; unit/reset unknown | `foreign`; namespace caution [Z] [O] | Compare the exact S6 display, then natural increment/reset behaviour. S6 is not the binary R6 relay and no fixed FWT offset is established. |
| Counter pair with competing interpretations | 04 / 59 and 60 | Candidate `w59 + 7200*w60` seconds | `conflict` [ZR] [S] [SR] | Establish rollover, counting conditions and reset trigger. One source relates it to time since a hygiene cycle, another to operating hours. Neither meaning is proven for this profile. |
| Wärme | — | Displayed energy, kWh; origin/period/reset unknown | `unmapped` [Z] [ZR] [S] | Obtain a direct register/word-width mapping and a documented accumulation period before publishing heat energy or COP. |
| E.Arb. | — | Displayed energy, kWh; origin/period/reset unknown | `unmapped` [Z] [ZR] [S] | Establish whether it measures or estimates electrical energy, its boundary and reset. Do not substitute input 23 or runtime × nominal power. |

FWT register numbers, Nabto object/address pairs, direct T300 registers and HESP
data-point IDs are separate namespaces. An apparent offset is not a conversion
rule: **do not turn direct address 65 into FWT address 865**. In particular,
the FWT comparison exposes wider runtime candidates on a different interface;
this does not establish direct addresses or word order for S2–S6. [O]

## D settings and PV configuration

This table describes reads. The [combined profile](T300_WRITE_ACCEPTANCE.md#combined-controls-since-0172b16)
includes D04. The standard and dedicated D04 profiles require an explicit
option to enable that switch. The configured D04 flag is
distinct from an active cycle, successful completion or any hygiene conclusion.
PV permissions, voltage thresholds and reported relay outputs are separate
quantities. [Z] [S] [M]

| Menu label | FC / address | Candidate interpretation / unit | Status / source | Required next evidence |
| --- | --- | --- | --- | --- |
| D01, Temperatur E-Heizstab | 03 / 3 | `w / 10` °C, heater target | `reference` [Z] [S] | Raw 430 and 440 matched 43.0 and 44.0 °C. With rc1 the readback and display also confirmed 430 → 431 → 430 (43.0 → 43.1 → 43.0 °C). Bounds remain provisional. |
| D02, Sprache | 03 / 6 | Enumerated language; 0/1 candidates | `foreign` [Z] [SR] | Compare the selected language; reject unknown codes. |
| D03, Display Standby | 03 / 9 | Configured minutes | `reference` [Z] [ZR] [S] [M] | Panel confirmed 10 → 11 → 10 minutes at raw 10 → 11 → 10. Bounds remain provisional. |
| D04, Legionellenfunktion | 03 / 25 | Configured flag, `0/1` | `reference` [Z] [S] | Both selections matched the display. Cycle timing and outcome remain separate questions. |
| D05, PV-Vorrang | 03 / 10 | Configured PV priority, `0/1` | `reference` [Z] [S] | Raw 0 → 1 → 0 matched Off → On → Off. The response to an external PV signal remains unverified. |
| D06, Zeit/Datum | 03 / 200–206, individually | Candidate clock fields below | `foreign` [Z] | Compare every field and the format; no clock writes or DST mapping follow from this source. |
| D07, E-Heiz AN Frischluft-Grenze | 03 / 11 | Conflicting candidates: `w - 100` °C versus `(w - 100) / 10` °C | `conflict` [Z] [ZR] [SR] [M] | Compare the raw word with the exact displayed signed threshold and unit. |
| D08, E-Heiz Keine Wärmepumpe | 03 / 12 | Configured heater-only selection, candidate `0/1` | `foreign` [Z] [SR] [M] | Compare D08; configured permission is not a relay-output measurement. |
| F22, PV mode | 03 / 88 | Source enum: disabled / PV / SG | `foreign` [Z] | Establish that this menu exists on the selected firmware and match the enum. |
| F23, PV heater threshold | 03 / 89 | Source `w / 10`, volts | `foreign` [Z] | Compare the configuration menu and unit; do not label it live `PV_Eheiz`. |
| F24, PV heat-pump threshold | 03 / 90 | Source `w / 10`, volts | `foreign` [Z] | Compare the configuration menu and unit; do not label it live `PV_WP`. |
| F25, PV heat-pump time | 03 / 91 | Source raw duration, minutes | `foreign` [Z] | Compare the menu, time base and function before assigning a duration entity. |

## Further installer settings from the direct source

These 21 fields were missing from the first inventory. Their addresses are
transcribed from the pinned executable definitions, not derived from menu
numbers, GLT offsets or neighbouring words. The descriptions and transforms
below preserve the source's claims; all remain unvalidated read candidates for
the selected device. An unspecified unit is not silently filled in.

| Menu/source label | FC / address | Source interpretation / unit | Status / source | Required next evidence |
| --- | --- | --- | --- | --- |
| F01, Fan speed operation | 03 / 50 | `w`; % | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F02, Filter change interval | 03 / 24 | `w`; Months | `conflict` [Z] | Python labels months; ESPHome labels days. Compare exact display unit and raw value. |
| F03, Cold operation temperature | 03 / 26 | `w / 10 + (-100)`; C | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F04, Auxillary function | 03 / 27 | Configured flag candidate `0/1`; unknown codes unresolved; not specified | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F05, Floor heating enable temperature | 03 / 28 | `w / 10`; C | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F06, Floor heating setpoint | 03 / 29 | `w / 10`; C | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F07, Aux hysteresis | 03 / 30 | `w / 10`; not specified | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F08, Maximum temperature | 03 / 31 | `w / 10`; C | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F09, Defrosting start temperature | 03 / 33 | `w`; Pa | `conflict` [Z] | Source label says temperature but source unit says Pa. Preserve the word and resolve both against the menu. |
| F10, Defrosting start temperature, 80% | 03 / 34 | `w`; Pa | `conflict` [Z] | Source label says temperature but source unit says Pa. Preserve the word and resolve both against the menu. |
| F11, Defrosting stop | 03 / 35 | `w / 10`; not specified | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F12, Delta T Mid T Low | 03 / 52 | `w / 10`; not specified | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F13, Compressor off hysteresis | 03 / 65 | `w / 10`; not specified | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F14, ModBus Unit ID | 03 / 36 | `w`; not specified | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F15, ModBus Baud Rate | 03 / 37 | `enum {"0": 9600, "1": 19200}`; not specified | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F16, ModBus Parity | 03 / 38 | `enum {"0": "None", "1": "Even", "2": "Odd"}`; not specified | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F18, USB Enabled | 03 / 81 | Configured flag candidate `0/1`; unknown codes unresolved; not specified | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F19, Display Contrast | 03 / 51 | `w`; not specified | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F26, Enable Fan Speed 1 and 2 | 03 / 92 | Configured flag candidate `0/1`; unknown codes unresolved; not specified | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F27, Fan Speed 1 | 03 / 4 | `w`; % | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F28, Fan Speed 2 | 03 / 5 | `w`; % | `foreign` [Z] | Compare the exact menu, raw value, unit and encoding on the selected firmware. |
| F20, Fault | — | Label only; no direct address in the source | `unmapped` [Z] | Obtain an actual direct mapping; a menu number is not an address. |
| F21, Reset | — | Label only; no direct address in the source | `unmapped` [Z] | Establish exact function and mapping independently. |

F18 is **FC03/81**, distinct from software **FC04/81**. F14–F16 describe device
communication settings; reading them does not configure the gateway or change
its UART. These rows grant no additional write capability.

## D06 clock: read-only candidates

The pinned Python `get_time()` reads seven words from **zero-based address 200**.
It omits the function argument; the documented MinimalModbus default is FC03.
The list below follows executable indices, without subtracting one again. [ZC] [MM]

| D06 field | FC / address | Source interpretation / unit | Status / source | Required next evidence |
| --- | --- | --- | --- | --- |
| Hour | 03 / 200 | Integer hour | `foreign` [ZC] | Compare with the displayed hour and selected display format. |
| Minute | 03 / 201 | Integer minute | `foreign` [ZC] | Observe a normal minute transition with a common reference clock. |
| Weekday / Tag | 03 / 202 | Source enum 1–7 | `foreign` [ZC] | Compare the displayed weekday and numbering convention. |
| Day of month | 03 / 203 | Integer calendar day | `foreign` [ZC] | Compare with the date menu. |
| Month | 03 / 204 | Integer calendar month | `foreign` [ZC] | Compare with the date menu. |
| Year | 03 / 205 | Source adds 2000 to the raw year | `foreign` [ZC] | Compare the full year and establish its supported range. |
| Clock format | 03 / 206 | Source enum: 0 = 12-hour, 1 = 24-hour | `foreign` [ZC] | Compare the format menu. **This is not a DST flag.** |
| Som./Win. Auto | — | Daylight-saving automation setting | `unmapped` [ZC] [M] | Find an independent direct-register assignment; do not borrow 206 or a FWT/Nabto clock field. |

A read match does not establish clock-write layout, write function, atomicity,
time-zone handling, daylight-saving policy or persistence. The source's seven-word
block read is also not a device-wide block-read compatibility guarantee. No
seconds register is established by this source.

## Manufacturer GLT reference: separate namespace

Zimmermann's **GLT 2.0/3.0, V1, 20 February 2026** describes factory address
**41**; the direct profile uses **20**. Its **FC06** write statement applies to
GLT. The T300 section lists clock **4x2150–2155**, **Sommerzeit 4x2008** (not
explicitly automatic DST), **D04 4x2025** and **target 4x2000**. These GLT
addresses establish no offset conversion to direct registers. The document
states a **20–55 °C target range** and **65 °C for D04**, versus **70 °C** in
the older manual. The T300 3.0 manual currently linked by the manufacturer also
states a weekly **70 °C** cycle (printed page 10); document age alone therefore
does not resolve this discrepancy. That manual describes time/date on printed
page 12 but supplies no direct Modbus register or clock-write procedure.
The 2026 T3003.0 manual explicitly identifies software **210**, rather than
this profile's `0038`; its date is not evidence that it applies to the selected
controller. [M3]

Target ranges also differ: the 2019 operating manual's FAQ states **15–60 °C**,
the GLT table states **20–55 °C**, and the pinned direct ESPHome number entity
chooses **10–65 °C** in one-degree steps. These are document/interface claims,
not a device-validated common write range. Do not select one, combine them or
use the read decoder's plausibility range as write authorization. Confirm the
actual menu and permitted increments before exposing a target control. [M] [G] [S]

## Finite, question-driven reading list

This list defines what a later controlled reader would need to answer. It does
not execute reads or add registers to the 30-second production poll. Use the
entry's existing connection owner and serialize single-register requests; avoid
another client, address sweeps, speculative neighbouring registers and automatic
retries after an exception, malformed response or timeout.

1. **Reuse current observations first.** Compare existing T20/T21, menu B,
   A/C and R2–R6 cache values with their specific screen labels. Record raw words,
   receive boundaries, selected FC/address, unit, freshness and display precision
   in private evidence; a device clock is not the observation time base.
2. **Reuse D01 and D03–D05 from the reference cache.** Compare future
   observations with the [existing evidence](T300_REGISTER_MATRIX.md).
   Other candidate addresses include FC03/6, 11 and 12. D07 still has
   competing scale hypotheses.
3. **Resolve D06 before designing clock control.** Read FC03/200 through 206
   individually, without writes. Compare all seven fields and, where useful,
   a second finite snapshot around a normal minute change. Leave automatic
   summer/winter time unmapped.
4. **Read only candidates with a matching visible question.** T9 → FC04/17,
   P19 → FC04/19, E18 → FC04/22, shared T14/P14 → FC04/29 once, S6 → FC04/65,
   alternate B → FC04/79. Preserve ambiguous words; no physical meaning is
   established by a plausible-looking number. Input 23 remains deferred until
   a corresponding display/meaning is identified.
5. **Treat counters as a separate validation.** FC04/48 and the pair 59/60 need
   their own display/rollover/reset evidence. Neither a static match nor a
   two-hour arithmetic pattern proves operating hours, hygiene completion or
   a direct FWT offset. Observe natural events; do not force a load or cycle
   merely to give a counter a name.
6. **Keep unmapped fields out of a read plan.** PVT9, Hitze/Kälte, live
   PV_Eheiz/PV_WP, S2/S3/S5, Wärme, E.Arb. and DST automation need a source-backed
   address or an independently observed protocol mapping first. The source-backed installer
   candidates require their own finite, explicitly selected read group and exact
   menu comparisons; they are outside the current acquisition. F20/F21 remain
   unmapped despite being named by the source.

Before a new runtime mapping, retain the successful request/response pairing,
invalid/unavailable cases, the selected interpretation and counterexamples.
Configured targets and flags are not physical output measurements. The existing
read-only release and its entity identities remain the baseline. [I]

## Offline analysis and control profiles

The independent [offline journal analyzer](T300_ANALYSIS.md) reports source
integrity, decoded core polls, gaps and bounded compressor-relay cycles. It does
not promote candidates to entities, establish natural operation or authorize
device writes.

`t300_write_plan.py` prepares immutable D04 and temperature intents. Temperature
intents require an explicitly sourced write range; the read plausibility range
is not authorization. Calendar proposals preserve register 206 and describe an
unordered target only. They authorize neither FC16 nor a sequence of FC06 writes.

`t300_commands.py` coordinates requests from the enabled controls. It
requires a verified single-frame port,
explicit capability policy and the existing owner's operation lock. It freshly
checks software, write permission and the current value before one writer call.
Errors and mismatches inhibit further writes until explicit read-only
reconciliation, including when a missing ACK is followed by a matching value.
Neither F17 nor a rollback is written by this component.

The synthetic loopback tool `tools/check_t300_write_transport.py` distinguishes
one API call from one wire frame. With modbus-connection 4.12.8/tmodbus 1.1.0,
native HA repeats a Busy response internally, whereas a lost ACK remains a
timeout without a replay. API-level acquisition receipts therefore bound a
backend operation, including pacing and possible internal retries; they cannot
establish a count of physical transmissions.

The adapter in `t300_strict_port.py` uses the public `tmodbus` factory with Busy
and failure retries disabled and a one-attempt response strategy. Synthetic
loopback checks also cover lost ACKs, cancellation and malformed responses. It
requires an exclusive owner handover. The 0.17.2b3 D04 opt-in candidate
connects it only after the former owner is fully closed; it never runs alongside
that entry's native owner. The earlier isolated dependency-patch
experiment has been retained privately as historical evidence; no dependency
patch or production override is shipped by this preparation.

Version 0.17.2b2 retained read-only setup. Version 0.17.2b3 introduced the
optional D04 control with a persistent marker and an entry/endpoint-bound
guard. Device and display checks now cover D04 in the standard and combined
profiles. The [acceptance record](T300_WRITE_ACCEPTANCE.md) distinguishes
the seven settings from the retired minute experiment. Existing calendar
requests can only be reconciled by reading. Full calendar control remains open.

[I]: https://github.com/DNier/proxon-hesp-homeassistant/blob/6cc17760fdf3e041977466f85a8fc33b621c2feb/custom_components/proxon_hesp/t300.py#L21-L71
[Z]: https://github.com/zathras777/t300/blob/d24b5c1aa241a7b3d5f0acadceb9023ab4309aa8/t300.py#L10-L157
[ZC]: https://github.com/zathras777/t300/blob/d24b5c1aa241a7b3d5f0acadceb9023ab4309aa8/t300.py#L224-L234
[ZR]: https://github.com/zathras777/t300/blob/d24b5c1aa241a7b3d5f0acadceb9023ab4309aa8/registers.md
[S]: https://github.com/steuerlexi/proxon-t300-esphome/blob/074af63b6e975bf26c7a71a1c0127bb3b06e6e6d/proxon-t300.yaml
[SR]: https://github.com/steuerlexi/proxon-t300-esphome/blob/074af63b6e975bf26c7a71a1c0127bb3b06e6e6d/README.md#-modbus-register-tables
[O]: https://github.com/Olf1337/ha-proxon-control/blob/12e49e0475db4f996c1d7810ad872944c54e22a7/custom_components/proxon_control/registers.py#L189-L195
[M]: https://www.zimmermann-lueftung.de/fileadmin/user_upload/downloads/20190423_ZIM_Bedienung_P-Serie_T300.pdf#page=13
[MM]: https://minimalmodbus.readthedocs.io/en/stable/apiminimalmodbus.html#minimalmodbus.Instrument.read_registers
[G]: https://www.zimmermann-lueftung.de/fileadmin/user_upload/GLT_Adressen_2.0_3.0_Modbus_Holging_Input_1_1.pdf#page=11
[M3]: https://www.zimmermann-lueftung.de/fileadmin/user_upload/2026_ZIM_Bedienungsanleitung_T300_260916_1.pdf#page=5

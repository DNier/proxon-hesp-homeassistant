# P2 controls in Home Assistant

**Experimental.** For a PROXON P2 with LT-ZIM V1.6 and BDE Comfort. Existing entries keep
their current reception and recording settings. The four control permissions
are off by default, including for entries already using the P2 display option.

Use only one additional controller on the bus. The interlock covers a
single Home Assistant entry. It cannot coordinate two adapters on the same
bus, a separate diagnostic client or another Home Assistant installation.
Keep the physical BDE connected and within reach while evaluating this release.

## Enable only the controls you need

1. Open **Settings → Devices & services → PROXON HESP** and configure the
   HESP entry for the P2. The T300 has its own options.
2. Select the P2 reference display and **Configure BDE controls**
   (**BDE-Bedienung konfigurieren**).
3. Select individual permissions. Check existing automations before granting
   access. Automations and dashboards can operate the new entities.
4. Save. The entities appear on the existing device, without reloading the
   receiver or sending a command. Assign them to your dashboard as needed.

Open the same page and clear individual permissions to revoke them. Existing
entity IDs are retained and revoked controls become unavailable. Clearing
the P2 display option or changing the HESP gateway address or port removes
all four permissions. Changing the entry name retains them.

## When each entity is available

All four controls require a fresh compressor reading of **0 rpm** and
the observed valve word `25000000` (defrost and changeover off). A target
change also requires a room reading between 20.5 and 22 °C.
Mode, fan and boost changes additionally require a target of **21.0 °C**.
If the compressor starts or the target changes during intensive ventilation,
use the BDE to end it manually if needed.

| Home Assistant entity | Choices | Required passive readings |
| --- | --- | --- |
| BDE operating mode · select | Comfort or Eco winter | Either mode, requested level 3, intensive ventilation off |
| BDE Eco winter fan level · select | Fixed level 2 or 3 | Eco winter, requested level 2 or 3, intensive ventilation off |
| BDE Comfort target temperature · number | 20.5 or 21.0 °C | Comfort, requested level 3, intensive ventilation off, target at one of these two settings |
| BDE intensive ventilation · switch | On or off, only with a 30-minute duration already set on the BDE | Comfort, requested level 3 when off or 4 when on |

To return from Eco winter at level 2, restore level 3 first. Grant both
selectors if you want to do this through Home Assistant. No command changes
a second setting automatically.

These entities follow regular panel broadcasts. The Eco selector displays
the **requested** level while in Eco winter. The separately reported
controller level may differ. The stored Eco setting is not inferred in
Comfort. See [panel readbacks](BDE_READBACKS.md) for the distinction.

Missing or inconsistent readings can make a control temporarily unavailable,
including during a transition. A requested change is checked separately
against the current operating state and direct panel replies. Mode changes
also require a stored Eco level of 3. The boost switch verifies that the panel
is already set to 30 minutes and leaves that setting unchanged. This check is
made at command time. An available control does not guarantee that the
change can be sent. Check the BDE before any further action if the outcome
is uncertain. Home Assistant does not show a requested value as confirmed
until the regular readings reflect it.

## Command and confirmation

The HA control path has been exercised offline. The original individual
interventions used a separate field client. Their results do not guarantee
a transmission window in HA or support on another controller.

| Control | Panel setting | Format | Additional direct prerequisite |
| --- | --- | --- | --- |
| Mode | `0191` | uint16, 3 Comfort, 2 Eco Winter | `0196` must be 3 |
| Fixed Eco level | `0196` | uint16, 2 or 3 | Eco Winter in cyclic telemetry |
| Room target | `0194` | float32 °C, 20.5 or 21.0 | Comfort in cyclic telemetry |
| Intensive ventilation | `019A` | one byte, 0 or 1 | `0195` must be 30 minutes |

All multibyte fields are little-endian. The panel setting and the
cyclic value use different routes. The two diagnostic points `0192`
and `019D` are never written. This control path does not change heating or
cooling permission, duration, fan calibration or schedules.

1. An explicit service call reserves the existing receiver for one operation.
   An active clock change on the same entry excludes panel actions and vice versa. The receiver
   still records and decodes traffic. A matching current value requires no
   bus traffic. There is no queue or background query.
2. The receiver verifies the 98-frame cycle, checksums, trigger timing and
   three matching samples of every baseline field. A change of endpoint,
   permission, connection or state aborts the operation. Only an isolated
   `02D9` response can qualify a slot. The readiness check cannot guarantee
   physical bus timing downstream of TCP.
3. Each prerequisite and current panel setting needs a separate direct
   read. The panel baseline must be 4.5–11 seconds old at the change.
   A single setting command is allowed only with at least 22 seconds left in
   the 90-second operation. Each reply needs the exact route, point, size,
   checksum, timing and a clean following `02DF` request.
4. Acknowledgement alone is insufficient. Success requires a matching
   direct readback, forwarded demand and coherent cyclic values, including
   both fan commands and the controller level. After a boost change the
   direct switch reply can precede `0208`. The receiver then waits passively
   for the controller and the subsequent flags, demand and both fan commands.
5. The diagnostic result distinguishes an abort before the change from an
   attempted change without full confirmation. A timeout, discrepancy or
   disconnect never causes a retry or compensating command. A sent command
   may already have taken effect. Check the panel before another action.

## Timing on the reference path

The receiver waits for more than 300 regular frames and at least 16 seconds
on the same connection. It checks the complete cycle against a fixed header
fingerprint. The reference interval between triggers is 4.75–5.05 seconds.
A split or combined receive resets qualification. A sequence change, bad
checksum, unexpected reply or gap over 350 ms ends the action.

Each pre-read and the SET need three clean preceding gaps of 72–95 ms
from the isolated `02D9` response to the next `02DF` request, plus three
consecutive matching lead-ins including the current one. In each lead-in
the trigger follows its request by 14–24 ms, the previous response by
90–110 ms and the response two pairs back by 190–220 ms. Its request must
arrive 71–91 ms after the preceding response. The socket must be writable,
with no pending input or buffered output, within 1.5 ms of processing the
trigger. These are receive times on one TCP path. They do not measure free
time on the wire.

A reply must arrive in less than 60 ms, followed at least 12 ms later by
the isolated regular `02DF` request, 66–100 ms after the trigger. Only
after a valid SET acknowledgement and this closing boundary can the
matching direct read use a single clean lead-in. It still needs three
clean gaps. No other request can use this exception.

The cyclic values must agree within 22 seconds of the SET. Once they
agree, a single readback may wait for a suitable slot up to 50 seconds
after the SET, within the original 90-second operation. Any conflicting
value still aborts the action. The receiver never retransmits a missed
request. Removing or disabling the control in Home Assistant cancels its
pending operation. A command already sent cannot be recalled.

## Evidence and limits

Of 748 observed trigger boundaries in 39 recordings, 134 passed the
pre-read and write timing checks, up from 67 with the earlier offline
candidate. All 134 were followed by a clean regular request. All 21 field
changes had matching cyclic values. In isolation, 17 direct readbacks were
recorded within 22 seconds and four more within 50 seconds. The historical
client used different prerequisites and scheduling. None of the archived
sessions reproduces a complete Home Assistant operation at the exact
original times.

An offline comparison used 243 overlapping 90-second starts and eight
directions per start. Regular packet times and grouping came from the
recordings. Operating values were simulated and panel replies were replayed
with recorded delays. Of 1,944 scenarios, 1,080 stopped before SET, 776
completed and 88 ended after SET without full confirmation. This is a
comparison on one set of recordings, not an estimate of live success.
Keep the controls disabled when these restrictions are unsuitable.

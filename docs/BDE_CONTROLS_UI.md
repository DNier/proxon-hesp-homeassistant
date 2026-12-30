# P2 controls in Home Assistant

> See [current controls from 1.0.0rc3](P2_CONTROL.md), [Eco](BDE_ECO.md) and [boost](BDE_BOOST.md). The following reference describes earlier releases.

**Experimental.** For a PROXON P2 with LT-ZIM V1.6 and BDE Comfort. Existing entries keep
their current reception and recording settings. The five control permissions
are off by default, including for entries already using the P2 display option.

Use only one additional controller on the bus. The interlock covers a
single Home Assistant entry. It cannot coordinate two adapters on the same
bus, a separate diagnostic client or another Home Assistant installation.
Keep the physical BDE connected and within reach while evaluating this release.

## Enable only the controls you need

1. Open **Settings → Devices & services → PROXON HESP** and configure the
   HESP entry for the P2. The T300 has its own options.
2. Select the P2 reference display and **Configure BDE controls**
   (**BDE-Bedienung konfigurieren**). Reconfirming the reference P2 can
   make an enabled clock button available to existing automations again.
   Check these automations separately. Neither automatic clock setting
   turns back on when you reselect the P2.
3. Select individual permissions. Check existing automations before granting
   access. Automations and dashboards can operate the new entities.
4. Save. The entities appear on the existing device, without reloading the
   receiver or sending a command. Assign them to your dashboard as needed.

If the entry changes or reloads during setup, reopen the options and review
the current settings. Restoring the previous values does not reactivate
an earlier form.

Open the same page and clear individual permissions to revoke them. Existing
entity IDs are retained and revoked controls become unavailable. Clearing
the P2 display option removes all five permissions and both automatic
clock settings. Changing the gateway address or port also clears the
display selection, which controls access to the manual clock button.
Confirm the hardware again before granting access on the new connection.
Changing only the entry name preserves the selection and permissions.

The integration checks the saved entry identity and connection before
each operation. Changes to entry data or options interrupt an operation,
even if permissions are restored immediately. If a command may already
have reached the BDE, [check its outcome](DIAGNOSTICS.md#offene-p2-aufträge-ab-019)
before trying again.

Resolve pending commands on the original connection before moving the
gateway. A saved clock journal binds the entry to that connection even after
the clock operation has ended. If an earlier entry was removed, its unresolved
commands still reserve the connection. For restored entries, check the HA
repair and [diagnostic flag](DIAGNOSTICS.md#wenn-der-frühere-eintrag-fehlt)
before granting control again.

## When each entity is available

Only one configured PROXON entry may own a gateway host and port.
Disabled entries can still hold unresolved commands. The diagnostic
export reports `endpoint_conflict: true` while a duplicate exists.
The check recognises equivalent address spellings locally. It cannot
identify DNS aliases, a hostname paired with its IP, or multiple adapters
on the same bus. Use a single control path for each installation.

All five controls require a fresh compressor reading of **0 rpm** and
the observed valve word `25000000` (defrost and changeover off). A target
change also requires a room reading between 20.5 and 22 °C.
Mode, fan, heating element and boost changes additionally require a target of **21.0 °C**.
If the latest cyclic message contains an invalid input, the affected
control waits for a valid replacement from that source. This also applies
to a request for the previously displayed value. The diagnostic export
lists affected fields under `bde_controls.rejected_inputs` while they are
missing. A rejected room reading only affects the temperature control.

After returning from Eco, target, heating element and intensive ventilation controls
wait for a new target report (`0227`) in Comfort. A target that arrived
before the mode change may still belong to Eco.

Repeating an already active or inactive boost setting skips the direct
preset check. A conflicting, damaged or ambiguous `0195` reply blocks
confirmation of that repeat for up to 30 seconds. A separate, later
reply confirming the 30-minute preset can clear the conflict for a new
request. This check is passive. An actual change still requires its own
direct preset check.

If the compressor starts or the target changes during intensive ventilation,
use the BDE to end it manually if needed.

| Home Assistant entity | Choices | Required passive readings |
| --- | --- | --- |
| BDE operating mode · select | Comfort or Eco winter, change mode on the BDE from 0.19.0 onward | Either mode, requested level 3, intensive ventilation off |
| Requested BDE level in Eco · select | Fixed levels 1–4 | Eco winter or summer, level 1–4, intensive ventilation off |
| BDE Comfort target temperature · number | 20.5 or 21.0 °C | Comfort, requested level 3, intensive ventilation off, target at one of these two settings |
| BDE intensive ventilation · switch | On or off, only with a 30-minute duration already set on the BDE | Comfort, requested level 3 when off or 4 when on |
| BDE heating element permission · switch | Explicit on or off | Comfort, 21 °C, level 3, intensive ventilation off and cooling allowed |

Use the panel to change mode. The **0.18.1** selector allowed transitions
between Comfort and Eco winter. Version 0.19.0 keeps its permission
and entity ID but rejects a change before any panel request. There is no
independent record of both stored heating and cooling permissions before
and after these transitions. This check also applies to automations. Asking
for the displayed mode only returns `unchanged` if the available reports
agree. See [panel evidence](BDE_READBACKS.md#operating-mode).

In 0.19.1, diagnostics show the questions
available on the reference panel in `bde_controls.panel_options`.
Comfort offers both choices. Eco winter and stove offer heating elements
only, Eco summer offers cooling only, and Off offers neither. An omitted
key means the question does not apply. A `null` choice means its stored
value is unknown. An explicit No requires independent evidence. After a
disconnect or a change of reference device the menu stays unavailable
until a fresh, consistent mode arrives. The menu grants no control rights.

### Heating elements in Comfort

Enable **Allow heating elements (Comfort)** to use the switch. Unknown
means a fresh pair is missing. Choose on or off explicitly. A toggle cannot
safely infer the direction. No permission indicates actual heater output.

Use `proxon_hesp.read_bde_permissions` with `config_entry_id` for a single
read under the same conditions. The reply contains `mode`, `heat_elements`
and `active_cooling`. This is also the read-only way to reconcile a pending
heat command. Its original status remains unconfirmed.

The action `proxon_hesp.set_bde_mode` accepts the same entry plus optional
`mode`, `heat_elements` and `active_cooling` fields. Omit settings to retain
them. The two permission fields take booleans or the selector values
`"yes"` and `"no"`. In this release only the heating element permission can
change. An explicit `comfort` or cooling Yes is a condition. An actual mode
change, a request to disable cooling or a question absent from the target
menu stops the whole call before transmission.

The operating mode sensor shows the two attributes in all five modes.
Only the Comfort comparisons currently supply Yes or No. Other applicable
choices remain unknown. Hidden questions display as not applicable.

### Reception and fan levels

Administrators can optionally set `observe_readiness: true` on
`proxon_hesp.get_p2_receive_timing` for a 15-second comparison of local
socket readiness with delivery to Home Assistant. It uses the existing
connection without reading any bytes itself. An interrupted comparison
returns no measurement. The timing requirements for commands are unchanged.

With the Eco permission enabled, `proxon_hesp.read_bde_eco_level` takes
`config_entry_id` and makes one direct query. Its response separates
`raw_0196`, `stored_level`, `requested_level` and `controller_level`.
The controller can override demand. This read does not change settings or
clear a lock. A fixed level 4 leaves boost and its timer off.

The Eco selector continues to show **requested** level. This gives
Home Assistant a starting point for next/previous commands even when the
stored choice is unknown. From 0.19.0 the `stored_level`
attribute shows the independently confirmed Eco choice from `0196`.
If the same demand arrives twice without a new valid cyclic boost report
(`01F8`) between them, HA clears the stored selection. This also applies
when the first demand has expired. Its value can only invalidate a choice.
It cannot confirm one or identify Auto. A delayed older `0196` cannot
restore the choice after a damaged or split reply.
A fresh direct reading can support a new action. It cannot reinstate an
automation step that lost its confirmation, even within the same receive.
Selecting that same demand without confirmation returns an error before
any query. A different choice still requires an independent pre-read of
the previous level, one SET, a cyclic echo and direct readback. A conflicting
or rejected current reply blocks the operation. See [panel readbacks](BDE_READBACKS.md).

The optional fan comparison sensor keeps its existing state for the request
versus the controller. With a confirmed Eco selection and a valid
comparison, its attributes also show the stored level and which reports
match it. Both attributes disappear when either the comparison or the
selection expires. A mismatch never triggers an adjustment.

After a return to Comfort, the central target control waits for the next
regular target report (`0227`) following the Comfort report (`020A`).
The same applies when a [target arrives during a gap](../tests/test_p2_target_safety.py)
in mode reporting. If the preceding mode was unknown or at least 30 seconds
old, a later Comfort report cannot validate that target retroactively.
The sensor may still show the reading. HA cannot use it to reserve a change
or report that the target is already set.

An unknown valve word (such as `006C = 67000000`) blocks changes but
does not invalidate a fresh operating mode from `020A`. When the current
value is known and writes are blocked, the entity exposes `write_blocked: true`
and the card shows a lock. A lost connection, an expired or rejected reading
or a missing mode context still makes the affected value unavailable.
A requested change is checked separately
against the current operating state and direct panel replies. The boost switch verifies that the panel
is already set to 30 minutes and leaves that setting unchanged. This check is
made at command time. An available control does not guarantee that the
change can be sent. Check the BDE before any further action if the outcome
is uncertain. Home Assistant does not show a requested value as confirmed
until the regular readings reflect it.

If HA aborts a stop request before sending the change, intensive ventilation
may still be running. Check the panel and stop it there if needed. HA will
continue to reflect panel changes without trying the stop again. If the
stop was sent but could not be confirmed, check the panel and follow
the [recovery steps](#recovering-an-interrupted-operation-019-development).

The central temperature field follows HA's display unit. Its two verified
settings are 20.5 and 21.0 °C, equivalent to 68.9 and 69.8 °F or 293.65
and 294.15 K. Values between those settings and rounded alternatives such
as 69.9 °F are rejected. Check numeric literals in scenes and automations
when changing the display unit.

## Central target comparison

On the reference P2, **Target temperature** and the available Comfort
number show the last direct `0194` readback as `panel_target_c` in °C
and its agreement with the regular `0227` report as `target_comparison`
(`matching` or `different`). The passive sensor requires no control grant.
A single direct reply triggers an immediate comparison and expires after
30 seconds. Only the regular report supplies the entity value. Use the
command status for the outcome of an operation. Room thermostats and
schedules remain independent.

## Checking the mode and boost preset

With the relevant control enabled and permission to use its entity,
choose the P2 entry for either [one-shot query](BDE_READBACKS.md).
`proxon_hesp.read_bde_mode` compares the regular mode with the direct
word from the panel. `proxon_hesp.read_bde_boost_preset` reads the saved
preset in Comfort without starting a run. Both use the shared connection
and require a safe window. Neither action can change a setting, settle a
pending write or start automatic polling.

## Intensive ventilation timer

**Intensive ventilation and preset (Comfort)** uses the existing switch
permission. The BDE offers 30 to 120 minutes in five-minute steps. Set
the duration on the panel. Only 30 minutes has a verified direct reply
on the reference P2. The duration number is restricted to the isolated HA
simulation until the write encoding and readback are established.
The active sensor, switch and optional timer can show an
`unconfirmed_preset_code` matching another menu value. This code has no
assigned unit and cannot authorize a command or establish a countdown.

From 0.19.2 the reference P2's **Intensive ventilation active** binary
sensor shows the timer attributes even without a control grant. Both this
sensor and the switch show fresh `requested_level` and `controller_level`
together. The controller can lag behind demand. The sensor's optional
`operating_limit` explains a restriction such as a running compressor or
an unverified target. Its absence grants no permission. The 21 °C target
and stopped compressor describe the recorded switch trial. The actual
write path remains limited to that operating point.

The optional timer sensor shows the latest preset readback for up to
30 seconds. A separate attribute retains the duration verified when HA
started the current run. A manual start or an interrupted observation
can leave the remaining time unknown even when a preset is visible.
The timer uses receipt timestamps. A missing or ambiguous flag timestamp,
a gap over 6.5 seconds, or processing a flag more than 6.5 seconds late
invalidates continuity. An unknown preset during a continuous run cancels
the estimate but keeps the verified start duration. A later preset cannot
restart that countdown. Only a regular OFF report ends the run. Reaching the estimated end
does not send a command.

After OFF, the diagnostic export includes `bde_boost_last_run` for a
continuous sequence of regular reports. Save it before the next start
or connection change. Its elapsed times describe receipt at HA and
cannot distinguish a manual stop from a timeout.

## Command and confirmation

The diagnostic sensor `bde_command_status` appears when a control is
enabled or an operation needs recovery. It stays readable after a
disconnect or permission change. Its `setting` attribute identifies the
control. The sensor distinguishes `preparing`, `confirming` and
`confirmed`. A repeated request for an already active value reports
`unchanged` without sending a command. After an uncertain attempt,
`reconciled` means that the present state is known. The original journal
outcome remains `unconfirmed`.

The `refused` status applies to an unsafe mode transition, an ambiguous
saved Eco selection or conflicting panel feedback before the request.
The sensor exposes the specific `refusal_reason`. For conflicting input
before the request, the diagnostics export also identifies the field in
`bde_controls.panel_conflict`. For an interrupted operation,
`missing_confirmation` identifies the original gap in confirmation.
After recovery, `resolution` describes how HA established the current
state. The original gap remains visible for that result.

When HA withholds a prepared message, `abort_step` and `abort_reason` on
the same operation distinguish a skipped change from a skipped readback.
At `set`, HA withheld the change itself. At `readback`, HA already
handed off the change and cannot yet confirm its effect. A missing reply
alone does not establish that HA withheld a message. The extra fields
and counters reset when the entry reloads. An unresolved journal entry
continues to block control.

For a [three-export comparison](DIAGNOSTICS.md#drei-diagnoseexporte-zur-intensivlüftung-vergleichen),
`bde_controls.reservations_started` must increase by one per change.
It counts attempts to reserve an operation even if saving fails or the
operation ends before the first query. A request that is already satisfied
does not increment it. With older exports that lack this counter, an
extra attempt before the first query may go undetected.

Pending input can also prevent an `unchanged` result. A later report may
settle the discrepancy for a new request. HA never retries the old one.
After a gateway change and explicit reauthorization, a closed record from
the previous gateway cannot hide a new `unchanged` or `refused` result.
An unresolved record belonging to another gateway still blocks control.

For automated follow-ups, [check the result in the same HA run](BDE_AUTOMATION.md#bei-übersprungenen-aktionen-mit-fehler-abbrechen).
Home Assistant may silently skip an unavailable entity. The local action
`proxon_hesp.require_bde_result` raises an error if that step has no matching
confirmation or verified unchanged result. It never requests device data.

The optional `conflict` attribute identifies the first incompatible
measurement, including an out-of-range value. It makes no claim about
who changed the setting. The receiver checks the initial state even while
HA saves the intent. Each validated packet can stop the operation, including
a transient change followed by the previous value in the same receive.
An observed `019D` or `0192` reply can veto a conflicting starting state.
Neither reply can replace a required pre-read or authorize transmission.

For automations, the sensor carries the calling HA context when it reports
the outcome. HA can skip an unavailable switch and leave an earlier
`confirmed` state visible. Check for a fresh confirmation for the same
context, setting and target. The [German automation example](BDE_AUTOMATION.md)
uses a single action per run. A later passive reconciliation is separate.

The HA control path has been exercised offline. The original individual
interventions used a separate field client. Their results do not guarantee
a transmission window in HA or support on another controller.

| Control | Panel setting | Format | Additional direct prerequisite |
| --- | --- | --- | --- |
| Mode in 0.18.1 | `0191` | uint16, 3 Comfort, 2 Eco Winter | `0196` had to be 3. Version 0.19.0 blocks mode changes before this read |
| Fixed Eco level | `0196` | uint16, 1–4 | Same Eco mode throughout, boost off |
| Room target | `0194` | float32 °C, 20.5 or 21.0 | Comfort in cyclic telemetry |
| Heating element permission | `023F` | uint16, 0 or 1 | `0191` Comfort, `022A` Yes, matching `023F` and `028F` |
| Intensive ventilation | `019A` | one byte, 0 or 1 | `0195` must be 30 minutes |

All multibyte fields are little-endian. The panel setting and the
cyclic value use different routes. The two diagnostic points `0192`
and `019D` are never written. The integration never writes to `028F` or changes
cooling permission, duration, fan calibration or schedules.

1. An explicit service call reserves the existing receiver for one operation.
   An active clock change on the same entry excludes panel actions and vice versa. The receiver
   still records and decodes traffic. An incomplete permission comparison needs fresh reads. There is no queue or background query.
2. The receiver verifies the 98-frame cycle, checksums, trigger timing and
   three matching samples of every baseline field. A change of endpoint,
   permission, connection or state aborts the operation. Only an isolated
   `02D9` response can qualify a slot. The readiness check cannot guarantee
   physical bus timing downstream of TCP.
3. Each prerequisite and current panel setting needs a separate direct
   read. The panel baseline must be 4.5–11 seconds old at the change.
   A single setting command is allowed only with at least 22 seconds left in
   the 90-second operation. The final check after the socket readiness
   test must still leave the full 22 seconds. Each reply needs the exact
   route, point, size,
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

## Recovering an interrupted operation (0.19 development)

Before any operation that could change a setting, Home Assistant atomically records one reservation
in its private configuration directory under
`proxon_hesp/bde-<entry_id>/latest.json`. This is a local interlock. It
contains the gateway address and entry identity. Keep it private and include
the directory in backups. A new request always needs its own fresh checks.
Startup, reload and reconnect never schedule an old operation.

An unresolved reservation blocks all five controls and clock changes.
Telemetry and ongoing recordings continue during an operation. Check
**Settings → System → Repairs** for the affected entry. A storage error
or a different device binding needs investigation. Do not remove the record.
For a fixed level in either Eco mode, HA can clear the lock when an isolated
`0196` reply agrees with the preceding regular cycle and three new cycles
on the same connection. The same Eco mode and fixed level (1–4) with boost off are required. HA
does not send a query to get this reply. The journal records this as
`resolution: panel`, with the original outcome still unconfirmed.

If the choice remains unclear, check the stored selection in the physical menu.
An administrator can run `proxon_hesp.reconcile_bde_eco_level` with that
entry, the current operation ID and a fixed level from 1 to 4. This action only compares
the operator's reading with fresh, matching Eco demand with boost off.
Mode, demand, reported level and boost flag must each be less than six
seconds old, measured from the first byte of each report.
A conflicting or rejected current `0196` blocks manual reconciliation too.
The first demand after a restart cannot cancel that objection, even when
the display value has already been cleared. A fresh matching reply can
replace it. After 30 seconds or a change of mode or connection, the old
reply is no longer considered. A new demand alone never resolves the lock.

For mode, target and boost, reception alone can clear the interlock.
Target recovery requires Comfort. A bound P2 can reconcile boost in
Comfort and, from 0.19.2, also reconcile OFF in Eco winter at matching
levels 2 or 3. This does not establish a stored Eco choice. The command
sensor shows `boost_request` and the separate `boost_observed` at
reconciliation. Diagnostics retain `unconfirmed` and the missing check,
and record the new observation separately. No command is retried or reversed.
The [qualification plan in German](P2_CONTROL_QUALIFICATION.md) covers
backup, rollback and the outstanding physical HA check.

Passive recovery checks the complete 98-frame fingerprint and checksums on a
single connection. It needs three identical cycles of mode, target, boost,
requested level and matching controller stage. Each rotation takes 3.5–6.5 s
and the three together take 13–17 s. A gap over 1.5 s resets the evidence.
These observation limits allow bundled HA receives. They cannot qualify a
transmission. Every new command starts the stricter timing checks from zero.

## Passive timing diagnostics

With the P2 reference display selected, `bde_controls.timing` records aggregate
counts for the current connection. It needs no control grant or recording.
An administrator can use `proxon_hesp.get_p2_receive_timing` with the loaded
P2 `config_entry_id` to read the counters without exporting captures. Compare
two snapshots on the same connection. For gaps over 350 ms the counters
distinguish a quiet receiver from a simultaneous delay of the local 100 ms
timer. Neither observation establishes the cause of the gap.

Use `recent.gaps` for the last eight read intervals over 350 ms and
`recent.bundles` for shorter intervals that ended with multiple complete
frames. Entries expire after ten minutes or when the series changes.
`callbacks` shows how many deliveries reached the HA reader for that
block. A single delivery may already contain several frames. Multiple
deliveries can accumulate while HA waits to resume reading. Their outer
times are diagnostic only. If a buffer has to be read in parts, callback
counts and times are omitted for every part.
[Comparing delays in one read interval](DIAGNOSTICS.md#eine-einzelne-lesepause-untersuchen)

The optional offline command `python -m tools.audit_bde_recovery <export.json>`
uses the original receive blocks in an HA event snapshot. An uninterrupted
run of at least 295 single frames is necessary before any request can qualify.
A shorter upper bound rules out a window even without timing data.
`longest_candidate_run` distinguishes consecutive qualifying rotations
from isolated matches. `longest_fast_candidate_run` additionally requires
the preceding request to finish in less than 14 ms including reader delay,
and each trigger to finish the shared frame and timing checks in less
than 1.5 ms from local delivery. `candidates_late_during_check` separates
triggers that missed this second deadline during those checks from those
already late at dispatch. The active path still needs its own final checks.
The `recent` report is absent with unread input or a closed or failed reader.
Archived streams without those measurements cannot establish this value.
Timing candidates never enable a command. Each action starts with a new gate.

The admin action also returns `recent.boost`. Its `action` describes which
transition matched the observed **starting** conditions, with boost off
for `turn_on` and on for `turn_off`. The current `consecutive_closed_slots`
count includes only matching rotations followed by an ordinary request
within 72–95 ms at both delivery and dispatch. A conflicting sample, even
in a partial first rotation, breaks the sequence. A match cannot establish
the 30-minute preset, socket readiness or a successful command.
The independent `recent.target` section applies the same timing checks to
the central temperature field. The initial setting is 21.0 °C for
`decrease` and 20.5 °C for `increase`. Each rotation must include a valid
room reading. Three closed slots match the number of steps for reading,
setting and verifying the target.

In Eco Winter, `recent.eco_level` compares the requested level with the
controller stage and both fan drives. The two starting states are
`from_request_2` (40% each) and `from_request_3` (52% each). Neither one
identifies the selection stored in the BDE. A separate `0196` reply is
required to distinguish the stored choice from current demand. The check
does not query the BDE. Changing levels breaks the current run.

A wall clock jump starts a new diagnostic series, including its counts
of consecutive slots and its ten-minute peaks. No comparison reserves
future slots. The actual command checks use monotonic clocks.
[Measurement details in German](DIAGNOSTICS.md#empfangszeiten-der-p2)

## Timing on the reference path

### Mode changes

The reference P2 connection tracks the 98-frame sequence while idle.
A mode request can reuse that sequence and fresh mode and boost reports.
After reservation it must observe a fresh, isolated board exchange:
a short read and response, or a cyclic report and its acknowledgement.
Only the address and length pairs listed in
[the timing code](../custom_components/proxon_hesp/hesp/bde_window.py)
can qualify. A completed change preserves the live sequence on the same
connection. Every command needs fresh input timing. Each
direct answer has to match its own request and the next regular request
must close the gap in order before another step can begin. A cold receiver
needs a full sequence. The first query has a 10.1-second deadline.
A missed handoff before the socket write leaves the same step pending
within its original deadlines. A transmitted SET is never repeated.
After an isolated direct reply, a TCP read may contain the next regular
request and subsequent complete frames within 350 ms of the trigger.
Every checksum and position in the reference cycle must match. This
batch cannot qualify another send.

A standalone mode change uses only `0191`. HA reads the starting mode,
writes once and reads it back. The selector returns after a matching
direct reply following the acknowledgement. It can show
`source: bde_readback` and `write_blocked: true` until the next cyclic
mode report takes precedence. The session keeps the journal open until
fresh mode and boost reports arrive. An automation calling
`require_bde_result` in the same context waits for that final result.

The response service `set_bde_mode` waits for full confirmation. When the
request also includes a permission, HA compares both stored choices and
the heat permission mirror across the mode change before proceeding.
A conflicting local choice stops the operation.
After the mode SET, a change to the valve word does not cancel the
remaining reads. A subsequent write must pass a new preflight. If a
mode change stays unconfirmed, three matching isolated 020A reports on
one validated connection can reconcile the current mode even when the
controller overrides the requested fan stage. Reconciliation never
reclassifies the original command as successful.

### Single-trigger operations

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
with no pending input or buffered output, less than 1.5 ms after local
transport delivery of the trigger. HA checks the intervals twice, when
the stream receives bytes and when the reader resumes. Both checks must
pass for the same trigger, reply and closing frame. A read spanning
multiple deliveries or part of a larger delivery cannot establish a unique
timestamp. Telemetry and recording continue, but the operation stops.
These are local times on one TCP path. They do not measure free time on
the wire.

A reply must arrive in less than 60 ms, followed at least 12 ms later by
the isolated regular `02DF` request, 66–100 ms after the trigger. Only
after a valid SET acknowledgement and this closing boundary can the
matching direct read use a single clean lead-in. It still needs three
clean gaps. No other request can use this exception.

A [timer](../tests/test_bde_silence.py) also checks for missing frames
while TCP remains connected. After the first receive, silence beyond
350 ms ends the action. For a request, the shorter deadlines for its
reply and the following `02DF` apply. If the event loop is delayed, the
receiver still checks both timestamps before continuing. Expiry ends
only the action. The receiver can record late frames, but a late reply
cannot turn an unconfirmed action into a success.

Before each pre-read, HA reserves at least 4.75 seconds per remaining
pre-read plus 22 seconds for confirmation. It checks again after socket
readiness. At SET the first pre-read must still be within 30 seconds and
the last pre-read within 11 seconds. The final readback must leave room
for its earliest closing request, 66 ms after the trigger.

If the final pre-read closes outside 72–95 ms on either clock, the next
SET would require three more full rotations. Their minimum total of
14.25 seconds exceeds the 11-second pre-read lifetime. HA aborts at this
boundary before sending a change. The 66–100 ms acceptance window for a
reply followed by its regular closing request is unchanged.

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

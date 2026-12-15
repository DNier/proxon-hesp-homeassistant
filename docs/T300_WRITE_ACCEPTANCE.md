# T300 control preparation and device acceptance

Release 0.17.2b2 contains the dormant control foundation and the expanded
read-only acquisition groups. Release 0.17.2b3 adds explicit, disabled-by-default
D04 setup and options as a device-acceptance candidate. Physical device and
display acceptance are separate from publication and synthetic checks.

A supervised field check on the reference installation (software 0038,
December 2026) switched D04 from off to on and back to off, one explicit
request each. Both writes returned their FC06 echo and matched the readback,
and the display confirmed the change. The controller reported its heat-rod
relay on for about 95 seconds. The shared meter showed a rise of about
1.49 kW near activation and a drop of about 1.50 kW near deactivation.
Other loads share this meter. These observations support the relay report
but leave the high-temperature schedule, completed cycle and behavior on
other firmware unverified.

The bounded minute experiment does not qualify complete date/time control.

## Combined controls since 0.17.2b16

Version 0.17.2 ships the combined profile as a stable option for software 0038.
Selecting `esphome_reference_combined` explicitly enables four switches and
three numbers. The [seven settings](T300.md#gemeinsames-bedienprofil) share
one connection, one operation lock and one pending-command journal. No
stored option grants an H201 write in this profile. A profile change neither
sends commands nor resolves earlier ones.

Before each change, the owner checks I81, H39 and the relevant regular
holding block (H0–3, H9–10 or H25). Only the requested word may be sent via
FC06. The same block supplies its readback. A timeout resumes polling with
30, 60, 120, 240 and then 300 seconds between attempts, including while a
command remains unresolved. The SDK never replays requests. An explicit
read-only reconciliation uses the current display value and the operation ID.
For A, C and D05 use raw 0 or 1, for D01 use tenths of a degree and for D03
whole minutes. D04 and Menu B also accept their dedicated display fields.

The [reference configuration](https://github.com/steuerlexi/proxon-t300-esphome/blob/074af63b6e975bf26c7a71a1c0127bb3b06e6e6d/proxon-t300.yaml#L421-L528)
supplies candidate registers. D01 narrows the upstream 10–80 °C grid to
20–70 °C. D03 uses the panel's minutes and upstream raw range.
Both sets of limits remain provisional.

On software 0038 the b16 combined profile completed 14 supervised changes.
Each FC06 echo, readback and display value matched the request. All seven
settings returned to their initial values with no pending command.

| Setting | Register | Initial → requested → restored |
| --- | --- | --- |
| A · Operating permission | H2 | On → Off → On |
| B · Water target | H0 | 50.0 → 50.1 → 50.0 °C |
| C · BOOST | H1 | Off → On → Off |
| D01 · Heat rod target | H3 | 43.0 → 44.0 → 43.0 °C |
| D03 · Display standby | H9 | 10 → 11 → 10 min |
| D04 · Legionella function | H25 | Off → On → Off |
| D05 · PV priority | H10 | Off → On → Off |

The controller remained reachable with A off. The D04 relay indication
followed the selection at the sampled points. These checks do not establish
BOOST heat output, a completed hygiene cycle or a response to an external
PV signal.

The panel supports D01 in 0.1 °C steps. HA accepted only whole degrees in
b16. On software 0038, a second supervised check with 0.17.2rc1 changed
D01 from 43.0 to 43.1 °C and restored 43.0 °C after display confirmation.
The FC06 echo, immediate readback and display agreed for each change.
Regular polls also recorded H3 as 430 → 431 → 430. The other six settings
stayed unchanged at those points, including Menu B at 50.0 °C. No command
remained pending. This check covers the step size at the tested values.
The D01 and D03 input limits remain provisional.

Starting with 0.17.2rc1, D01 uses the provisional-v2 source for tenths. Legacy H3
intents retain their whole-degree validation. Once either the starting or
requested H3 value contains a fractional degree, b16 cannot replay that
journal. Keep the journal intact when changing versions.

## Reference blocks with D04

The optional D04 variant shares the [seven reference ranges](T300_ESPHOME_REFERENCE.md)
and the existing stop policy. Selecting it requires the D04 permission.
The same owner supplies the switch and binary sensor from H25. Explicit
changes check firmware, F17 and H25 first. The port allows only H25 values
0 and 1 for writes. No permission grants a clock action in this mode.
Selecting the original read-only strategy keeps all writes disabled.

Admission limits are local to the integration. A D04 request must be less
than 30 seconds old and the preflight less than two seconds old at the SDK
handoff, including time spent waiting for the port. An unresolved intent
survives a restart. If the owner changes before the device reply or readback,
the pending change needs explicit reconciliation. The standard and combined
profiles have separate field checks above. The dedicated D04-only reference
variant still lacks an independent device check.

## Prepared behavior

An explicit, disabled-by-default option adds a native switch for the configured
D04 selection, using the existing entry's device identity. The separate Menu B
profile adds a target-temperature number based on the observed
20.0–55.0 °C range and 0.1 °C step on software 0038. The H0 field check
above used the combined profile. There is no calendar entity. Unknown values stay unavailable.
Service calls do not optimistically change displayed state.

The standard strategy binds a strict control owner only when D04 or the separate
minute qualification option is explicitly enabled. With both options off, the
standard strategy keeps the 17-register read plan and entity identities. Existing marked
history can still be loaded for an explicit, read-only reconciliation; setup
never creates or resolves an intent through that path.
Calendar proposals are not executable: no accepted direct clock-write procedure
or automatic daylight-saving register is established for software `0038`.

The prepared strict port uses the public `tmodbus` API with response retries and
automatic reconnect disabled. It cannot run alongside the current HA owner.
For a setup handover, the previous owner must be closed; polling,
preflight reads, the single FC06 operation and readback must then all share the
one replacement owner. Successful native unload explicitly waits for the
public unit disconnect and checks that it is no longer connected before a
replacement setup can run. Setup failures likewise close the new owner.
This covers this entry's prior owner; other masters and hostname/IP aliases
cannot be discovered by the local reservation. A dedicated gateway remains a
configuration precondition.
Reconnection never replays a command or resolves an uncertain command outcome.

## Durable intent and lifecycle

Before invoking a writer, the command controller freshly checks software `0038`,
F17 and the affected value, then persists a pending intent. This ledger is an
append-only private file under the integration's own configuration directory,
not an edit to HA's internal `.storage` files. It binds entry, local device
identity, normalized endpoint and unit. File and directory synchronization must
complete before a writer can be called.

A successful ACK and matching readback require a durable terminal event before
another write can start. Missing ACKs, mismatches, cancellation and persistence
errors leave later writes inhibited. Normal polls never clear pending intents.
After restart, a pending intent establishes uncertainty about whether a write
was attempted; it is not proof that a frame was transmitted.

The response-only `reconcile_t300_command` action names the pending operation
ID and takes exactly one current observation. Use `expected_legionella` for
D04 (`"on"` or `"off"`), `expected_temperature` for Menu B in °C, or the
existing `expected_raw` field. The action checks the observation against the
pending capability before sending any device request. It rereads through the
same bound owner and saves its result. The response retains the raw fields
and reports the previous, requested and observed settings in `display`.
The action never retries or rolls back a write. A changed endpoint or unit cannot reconcile a
previous device's pending intent. Setup retains a separate creation marker and
a monotonic internal entry
option, requiring the existing ledger on subsequent setups. Missing or corrupt
history never becomes a new empty ledger. Disabling D04 control preserves both
markers and the ledger. Reenabling it cannot resolve pending work. After a
transport error, wait for the read connection to recover before reconciling.

In the read-only reference profile this action waits for the next regular
seven-block poll. It reads H0 from the H0–H3 block or H25 from its own block.
The action issues no additional requests. It releases the operation lock while
waiting and checks ownership, operation ID and poll completion again under the
same lock. A failed poll, a different value or a timeout leaves the intent open.
Even a matching current state carries `acknowledged=false` for the lost echo.
Normal polling alone never reconciles a pending intent.

Unload revokes the command owner before waiting for its operation lock. Policy
generations prevent a queued request from reviving after disable/re-enable.
A refused unload may resume reads, but it does not revive revoked writes.
Changing control mode or connection settings in the UI is refused during an
active acquisition. Device commands are also inhibited while a read acquisition
is recording. Existing control entity registry entries are retained on disable
and reused on reenable; existing sensors and user metadata keep their identities.

## Concrete first device window

Deployment of this D04 candidate and the first device changes need the
separately agreed window. The following is preparation for that agreement,
not authorization.

1. Retain the current entry/device/entity registry, a backup and the existing
   released installation. Present the exact candidate and its rollback path.
   Install only the candidate explicitly approved for that step.
2. Read D04 and the clock through the existing owner. Match them with the device
   display and record software, UTC observation brackets, raw words and the
   selected timezone `Europe/Berlin`. Do not change F17 automatically.
3. For D04, agree the current selection and one exact desired selection. A
   request for the already-selected value is a no-op, not a write test. Enabling
   D04 can initiate the device's configured high-temperature function; its
   schedule and effect need separate observations. Manuals and the GLT table
   disagree on 70 versus 65 degrees; do not assume one from a register match.
4. Execute the agreed D04 request once, verify ACK/readback and obtain a short
   display confirmation. Any subsequent change back is a new explicit request,
   not an automatic reset. On an uncertain result, stop and retain the pending
   operation; reconnect/read/reconcile only explicitly.
5. Date/time comes next, after all seven read fields match the device. A possible
   first experiment is one minute field at a time away from an hour/day/DST
   boundary. Its exact before value, desired value, direct address and FC06
   hypothesis must be presented before a device write. The bounded prototype
   below supplies an execution path that remains disabled by default. One
   successful minute update would not
   validate year/month/day ordering, atomicity or automatic summer time.
6. Only after a direct clock-write procedure is established should the native
   date/time entity become available. Verify complete calendar readback, weekday,
   minute resolution, timezone, persistence and DST behavior independently. An
   optional target-temperature test likewise needs an explicitly sourced and
   accepted range; read plausibility bounds are not write limits.

After acceptance, release the approved extension normally and install it through
Marketplace. Preserve existing entities and user metadata. Synthetic transport,
storage and entity tests remain evidence about the code, not a substitute for
the display/device checks or the [actual reference-window review](T300_ANALYSIS.md).

## Read-only date and time preview

The optional `preview_datetime` on `read_t300_clock` compares a chosen minute
against the same D06 observation used for the HA time comparison. The preview
uses the HA zone selected for that invocation. It computes the ISO weekday
and leaves H206 unchanged. A missing or ambiguous local minute fails before
the device request. Input to the preview never arms an intent or supplies a
baseline for a later write. No target is saved with the raw device reply.

## Bounded H201 minute qualification

`t300_clock_minute_qualification` is a separate, disabled-by-default option.
Enabling D04 never grants this capability. No DateTime entity, automatic clock
sync or general raw-register writer is offered.

The response-only `qualify_t300_clock_minute` action requires the selected
entry, exactly one representation of the current D06 display and a
`target_minute` exactly two minutes larger. The before-minute must be 10–50.

- `expected_datetime` takes the local 24-hour display without an offset,
  e.g. `"2026-01-02 16:13"`. HA discards seconds and derives the ISO weekday.
- `expected_words` accepts the seven H200–206 values in order, e.g.
  `[16, 13, 5, 2, 1, 26, 1]`. The example target minute is `15`.

Both forms require a matching weekday, format 1 and valid, unambiguous
local minutes for the current display and target. The service checks the
current HA zone. The executor and journal retain the `Europe/Berlin`
validation context. Neither zone is detected from the device. Bare dates
and 24:00 are invalid, including in the read-only preview.

The standard strategy reads the seven fields individually. In the D06
reference variant each calendar observation uses two complete FC03 responses
from H200 through H206. No fallback to individual reads is attempted. The
read-only clock comparison requests a single block and never arms a command.
The separate read-only reconciliation of a pending minute request requires
two matching blocks and a firmware check on the current connection.

The in-memory diagnostic `read_diagnostics.last_clock_check` describes the
most recent preflight, readback or reconciliation pair. It compares each
complete copy with the frozen expectation for that phase, even when the
calendar fails decoding or the copies differ. A single copy leaves
`copies_equal` null. Neither a field match nor two identical responses
establish receipt of a write acknowledgement. The comparison never supplies
preflight values or resolves an operation. It adds no requests.

The same strict owner, operation lock and global durable guard cover D04 and
this action. The executor freshly reads firmware and F17, then all seven words
twice and requires identical copies matching the selected before-image. After
the pending intent is durable, lifecycle, policy, capture and freshness gates
are checked again. The beginning of the last actual **H201** read request must
be at most two seconds old before arming and at dispatch; a fresher H206 response
does not replace this check. In the block profile, the full preflight from
firmware and F17 through both blocks must also remain under two seconds at
arming and at the final SDK handoff. The standard profile retains its original
single-word timing. A slow durable save can leave a pending intent without
sending a frame. HA identifies the read-only reconciliation action for the
pending capability, including when a later request concerns a different setting.

Exactly one FC06 may target **holding register 201**. There is no retry,
reconnect, rollback, FC16, calendar-field write, H206 write or GLT-address
translation. The 30-second transaction deadline includes waiting for the owner
lock, reads, write and at most three complete double-calendar readbacks. Local
durability work is drained on cancellation even if that exceeds the deadline;
no late device write follows it. A matching ACK and full target readback must
preserve H200 and H202–206 exactly. Natural minute advancement can make this
deliberately strict experiment unconfirmed; it is not guessed away.

Lost ACKs, Busy responses, changed preserved fields, readback failures,
cancellation and unresolved persistence failures retain global inhibition for
all writers. Old D04 events remain version1 in the same append-only ledger;
typed clock events use version2 without rewriting earlier bytes. Once any
version2 event is appended, the b3 version1 decoder rejects that history when
loaded; b3 setup with D04 control enabled therefore fails closed. With D04
explicitly disabled, b3 skips ledger loading and can retain read-only operation,
but it cannot reconcile version2 history. Do not delete, reset or rewrite the
guard to downgrade. Rollback requires a decoder-compatible build, or explicitly
disabled controls with the complete history preserved for operator investigation;
read-only recovery does not resolve an uncertain write.

Only `reconcile_t300_clock_minute`, naming the pending operation and the
current D06 display in either form above, can clear that clock uncertainty
after fresh complete double reads. Any valid minute is allowed for this
read-only comparison. It requires no writer, F17 permission or enabled write
option and records `acknowledged=false`. Both successful actions return
`expected_before` from the original intent and `observed_after` from the
verified readback as local YYYY-MM-DD HH:MM alongside the original words.
A later observation may differ from the requested minute.
Setup and polling never reconcile automatically. The generic single-register
reconciliation action cannot resolve a clock intent.

Any first physical experiment still needs a separately agreed test release,
exact before-image, target, time window and display confirmation. Success on
H201 would qualify only that bounded observation. Full native DateTime remains
open until calendar update order, partial-update handling, minute advancement,
timezone and persistence are accepted independently. No DST-setting register
has been established.

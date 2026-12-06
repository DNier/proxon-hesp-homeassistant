# T300 control preparation and device acceptance

Release 0.17.2b2 contains the dormant control foundation and the expanded
read-only acquisition groups. Release 0.17.2b3 adds explicit, disabled-by-default
D04 setup and options as a device-acceptance candidate. Physical T300 writes
and display acceptance remain outstanding; publishing this candidate does not
establish them.

## Prepared behavior

An explicit, disabled-by-default option adds a native switch for the configured
D04 selection, using the existing entry's device identity. Target-temperature
and calendar entities remain dormant foundations; setup offers neither.
Unknown values stay unavailable;
service calls do not optimistically change displayed state.

The coordinator binds an initialized command guard only when D04 control is
explicitly enabled. Without that option, the existing 17-register read plan and entity identities remain the baseline.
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
ID and expected current raw value. It rereads through the same bound owner and
saves its result; it sends
neither a retry nor a rollback. A changed endpoint or unit cannot reconcile a
previous device's pending intent. Setup retains a separate creation marker and
a monotonic internal entry
option, requiring the existing ledger on subsequent setups. Missing or corrupt
history never becomes a new empty ledger. Disabling D04 control preserves both
markers and the ledger; reenabling it cannot resolve pending work. After a
transport error, explicitly reload the entry before read-only reconciliation;
there is no automatic command replay or rollback.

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
   hypothesis must be presented before a device write. This experiment and its
   execution path are not yet enabled. One successful minute update would not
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

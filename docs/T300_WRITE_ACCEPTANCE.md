# T300 control preparation and device acceptance

These components are unreleased preparations. Entry setup, options and services
do not enable them. The 0.17.1 read-only acquisition candidate remains separate.
No physical T300 write or display acceptance is implied by synthetic tests.

## Prepared behavior

Native HA entities represent the configured D04 selection, an explicitly bounded
optional water-temperature target, and a future device date/time control. They
use the existing entry's device identity. Unknown values stay unavailable;
service calls do not optimistically change displayed state.

The coordinator can bind an initialized command guard to its existing owner and
operation lock. The ordinary setup does not call this binding. With no binding,
the existing 17-register read plan and entity identities remain the baseline.
Calendar proposals are not executable: no accepted direct clock-write procedure
or automatic daylight-saving register is established for software `0038`.

The prepared strict port uses the public `tmodbus` API with response retries and
automatic reconnect disabled. It cannot run alongside the current HA owner.
Before a future setup handover, the previous owner must be closed; polling,
preflight reads, the single FC06 operation and readback must then all share the
one replacement owner. The port is not currently connected by entry setup.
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

Explicit reconciliation names the pending operation ID and expected current raw
value. It rereads through the same bound owner and saves its result; it sends
neither a retry nor a rollback. A changed endpoint or unit cannot reconcile a
previous device's pending intent. The caller must retain a separate creation
marker and require an existing ledger on subsequent setups: file deletion and
first use cannot be distinguished from an absent file alone.

Unload revokes the command owner before waiting for its operation lock. Policy
generations prevent a queued request from reviving after disable/re-enable.
A refused unload may resume reads, but it does not revive revoked writes.

## Concrete first device window

Actual deployment and the first device changes need the separately agreed
window. The following is preparation for that agreement, not authorization.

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

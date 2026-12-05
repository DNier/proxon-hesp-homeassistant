# Offline analysis of a T300 acquisition journal

`tools/analyze_t300_acquisition.py` analyzes one journal produced by the
integration's opt-in T300 acquisition. It uses only Python's standard library,
does not load Home Assistant and never connects to a gateway. It does not
change the production poll or add entities. Register candidates retain the
status described in the [register inventory](T300_REGISTER_INVENTORY.md).

```sh
python3 tools/analyze_t300_acquisition.py /private/path/t300-CAPTURE_ID.jsonl \
  --output /private/path/t300-analysis-UNIQUE.json
```

The output file must not exist; its initial permissions are `0600`. The source
is never modified. Exit status zero means a report was produced, not that the
device, the reference window or the full evaluation goal passed acceptance.
Exit status two indicates an input, argument or output error. Installation
observations and journal files belong in private evidence, not public fixtures.

## Source integrity and snapshots

The reader takes a bounded snapshot of the file prefix present when opened and
records its byte length and SHA-256. A digest identifies those exact bytes; it
does not authenticate the device. Source limits bound input, line length and
receipt count. Duplicate JSON keys, unsupported schemas and unsafe receipt
shapes are rejected rather than silently interpreted.

A snapshot of an ongoing acquisition can be analyzed. Missing session footers,
an unfinished final line and append activity remain explicit issues. Such a
snapshot does not establish final journal completeness. Receipts beyond a
snapshot's initial byte length are left for a later analysis. Sequence gaps,
counter contradictions and clock discontinuities remain visible; they are
never repaired by inventing records or filling in missing states.

## Polls, state changes and cycles

The analyzer distinguishes the profile's ordered 17-register core poll from
additional candidate reads. It compares field plausibility with the released
decoder and reports incomplete polls and unavailable values. A successful
backend response is not by itself a valid decoded temperature or relay flag.

A counted compressor cycle needs an observed `off → on → off` sequence with
continuous valid evidence across both transitions. A capture beginning with an
already-on relay or ending with an ongoing run does not provide a complete
cycle. Errors, uncertain ordering, incomplete polls and excessive gaps break
continuity. The default maximum gap is 90 seconds; a different value is an
explicit analysis policy, included in the report, not a change to polling.

Each transition is an interval between the bounding register observations.
Reported durations retain that uncertainty instead of presenting an exact
switching instant. Timestamps bracket host backend calls, including pacing and
possible internal retries. They are not original RTU frame timestamps or proof
that only one request frame was transmitted.

## Actual register coverage

The report separately counts observations for each of the 66 direct FC/address
identities in the pinned source set. Source membership does not establish that
an address is supported by this device, and a backend response does not validate
its interpretation. The existing core-cycle analysis remains a separate check.

Each identity reports actual attempts, successful backend responses, errors and
invalid sentinel words, with first/last observation times and bounded gaps.
Selection is taken from the saved journal header, not assumed from the current
software's list of available groups. Source identities not selected, selected
but never attempted, and unexpected observed identities remain visible. A new
reader cannot reconstruct values absent from an older capture.

A successful response containing `0xFFFE` or `0xFFFF` still counts as a backend
response and separately as a sentinel; it is not promoted to a decoded value.
Missing footers, parse/ordering issues or partial snapshots prevent a complete
coverage claim. A day of valid core polls and two compressor runs does not by
itself prove that every source register was observed or every screen was mapped.

## Reference-window review

The report keeps requested acquisition duration, observed core span, continuous
windows, gaps and counted cycles separate. The observed span is conservative:
from the end of the first valid core poll to the beginning of the last. A
timer configured for exactly 24 hours will normally yield a shorter observed
span. Allowing a modest margin, for example a 25-hour acquisition, can provide
at least 24 hours between complete poll boundaries; hard recorder limits still
apply. This document does not start or extend any capture.

The minimum observation check requires an intact closed journal, at least
24 hours of observed core span and two complete reported compressor cycles.
That span may contain gaps. Quality metrics must therefore still be reviewed;
widely separated observations do not establish representative coverage merely
because their span exceeds a day. The stricter continuous-window result is
reported separately.

Natural operation requires separate provenance, including any manual or
automatic interventions. A defrost interruption may split one water-heating
charge into several compressor runs; two reported runs are not automatically
two natural charge cycles. R4/heat-rod and R6/defrost reports need separate
context review. Neither relay cycles nor temperature matches prove
physical heat delivery, completion of a hygiene cycle, energy, COP, a unique
screen mapping or firmware-wide write compatibility. The report leaves natural
cycles and device/display acceptance unverified. It never completes the goal
or grants a device write or HA deployment permission.

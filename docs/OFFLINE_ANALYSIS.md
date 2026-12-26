# Offline capture analysis

Developer documentation · English. User instructions: [Diagnose und Aufnahmen](DIAGNOSTICS.md).


Use `--event` with inventory, replay or comparison to select the latest
automatic recording from a full diagnostic export; the default remains the manual
capture. Add `--event-index 0` for the oldest retained event (`1` for the next,
and `-1` for the latest). Older single-event exports remain supported:

```sh
uv run python -m tools.inventory_capture diagnostics.json --event --output tmp/event.json
uv run python -m tools.replay_diagnosis diagnostics.json --event --output tmp/event-replay.json
uv run python -m tools.compare_captures diagnostics.json --event \
  --before-end-ms 60000 --after-start-ms 60000 \
  --output tmp/event-comparison.json --report tmp/event-comparison.md
```

For comparisons, replace the example 60000 ms with the actual first event's
`elapsed_ms`; a short prebuffer means the event occurs earlier in the export.

Run from a development checkout after following [setup instructions](../CONTRIBUTING.md).
These commands do not connect to equipment. Store reports in the ignored `tmp/`
directory or another private location.

```sh
mkdir -p tmp
uv run python -m tools.inventory_capture capture.json --output tmp/inventory.json
uv run python -m tools.replay_diagnosis capture.json --output tmp/replay.json
uv run python -m tools.compare_captures before.json after.json \
  --output tmp/comparison.json --report tmp/comparison.md
```

Inventory retains unknown identities within supported frame shapes. Replay uses
the production decoder and therefore reports only implemented readings. A frame
present in inventory but absent from replay is not necessarily corrupt.

Replay also lists [P2 panel observations](BDE_READBACKS.md) under
`readings`. The counters `bde_boost_replies` and `bde_fan_replies` are
separate from `accepted`. The first and last values alone cannot establish
the order of two replies during a transition. Compare the original frames
between consecutive controller reports.

### Comparing time windows

Omit the second filename to compare two windows within one recording:

```sh
uv run python -m tools.compare_captures capture.json \
  --before-end-ms 30000 --after-start-ms 30000 \
  --after-event-ms 31000 --after-event-description 'Display observation' \
  --output tmp/windows.json --report tmp/windows.md
```

Times in this example are illustrative. Each optional event is relative to its
own recording start. Event deltas express temporal correlation, not causation
or a confirmed interpretation of a bit.

Windows are half-open `[start_ms, end_ms)`. The full stream is parsed first so
fragmented frames crossing a window boundary are retained. A frame is assigned
the timestamp of the TCP chunk that completes it, not an electrical bus timestamp.
The first observation in a window is a baseline, not a confirmed transition.

Reports include:

- complete three-byte identity, data point and payload length per group;
- new, missing and shared groups, distinct payloads and their frequencies;
- each actual payload transition, timestamp, previous value and changed bits;
- final observed values on each side, without assuming simultaneous sampling;
- available recording metadata, differences in capture conditions and byte coverage.

Bit positions are LSB-first, with zero-based byte offsets. Different payload
lengths remain separate groups and are not compared bitwise. Repetitions increase
frequency but not the transition count. Missing observations mean neither
unchanged nor off.

Unparsed bytes include noise, unsupported shapes, invalid candidates and incomplete
frames; the tool does not infer which cause applies. Reserved bytes 5/6 must be
zero under the existing inventory rules. Byte coverage and maximum chunk gap
refer to the **whole recording**, even when comparing windows. Gaps can reflect
silence or missing traffic, so complete exported-byte coverage does not prove
continuous capture of the electrical bus.

The inventory and comparison tools accept HA exports (`data.capture`), `capture`
wrappers and bare capture objects. Timestamps must be nonnegative monotonic
integers. Missing metadata remains `null`. Comparison output paths must differ
from the inputs and from each other.

### Candidate addresses and request/reply pairs (0.16.1)

From 0.16.1, inventory groups add an `address` object with candidate
`type`, `type_name`, `source`, `destination` and `header_le24` fields. Original
group identities, DP numbers and payload sizes remain separate. Ordered frame
observation rows retain their previous schema.

Each side of a comparison adds `address_analysis`: sorted participant/route
counts, candidate pairs, unmatched messages with reasons, unknown type frames,
and continuity breaks. Existing inventory and SET results remain present. The
analysis reuses the existing parser, checksum and ordered observations; it opens
no connection and sends no messages.

```sh
uv run python -m tools.compare_captures before.json after.json \
  --response-max-delay-ms 1000 --exchanges-only \
  --output tmp/exchanges.json --report tmp/exchanges.md
```

`--exchanges-only` selects a compact Markdown view; JSON retains all comparison
sections. It is mutually exclusive with `--sets-only`. Without either flag,
Markdown includes both SET and address/exchange sections. Maximum reply delay
is a nonnegative integer in milliseconds, inclusive; zero admits only messages
with the same recorded TCP timestamp and does not establish zero bus latency.

Pairs require reversed endpoint addresses, the same DP, wire order, an expected
query/response or set/confirmation type combination, and the configured delay
bound. Request and reply payload lengths may differ. Same-key overlapping
requests remain ambiguous through their latest deadline. Parser gaps and missing
frame indexes break continuity; windows and separate recordings never share
pending messages. Orphan, duplicate, late and boundary-limited observations stay
explicit. An unmatched reason describes failure of this matching model, not a
proven protocol error or offline device.

There is no established transaction identifier. A unique candidate pair does
not prove command acceptance, write permissions, payload meaning, a hardware
role or physical actuator effect. Raw payloads, including addresses other than
the main unit, remain private diagnostic data. See [address evidence and limits](ADDRESS_EVIDENCE.md).

### Targeted SET payload comparison

The comparison also contains a `set_analysis` view on each side. It reuses the
inventory's checksum-valid, ordered frame observations; there is no additional
wire parser. A first header byte whose low nibble is `1` is listed as a
**SET-type candidate**. This classification does not identify the sender as a
BDE, establish write permissions, or prove that a value controls an actuator.
Some cyclic SET payloads carry measured values or time rather than user commands.

```sh
uv run python -m tools.compare_captures diagnostics.json \
  --set-dp 0x01F8 --set-dp 0x03B6 --set-dp 0x0191 --sets-only \
  --output tmp/sets.json --report tmp/sets.md
```

`--set-dp` is repeatable; omitting it includes all observed SET-type data points.
The filter applies only to the SET view. `--sets-only` shortens Markdown while
JSON retains the general inventory and comparison. With no second input, the
same recording is shown twice unless different before/after windows are supplied.

Each complete identity (three header bytes, DP and payload length) has counts
for observations, unchanged repetitions, payload changes and new baselines.
Runs retain first/last observation times, old/new payloads and changed bits.
Byte offsets and bits are zero-based; bits are LSB-first. Multiple frames
completed in one TCP chunk retain their stream order, but do not acquire
invented sub-chunk times. A change is bounded by the last old and first new
observation, not assigned an exact electrical switching time.

The first observation in each window is a baseline. A payload length change,
intervening unparsed bytes, or an interval of at least `--set-max-gap-ms`
(default 30000) starts another baseline. Different lengths remain separate
identities; returning to an earlier length does not bridge across the intervening
format. This limit is an analysis choice, not a guaranteed bus cadence. Complete
exported-byte coverage cannot establish that no electrical bus traffic was lost.
Separate captures/windows do not establish an edge between their final values.

For photos, supply a private JSON list with `--before-observations` or
`--after-observations`. A sidecar replaces that side's embedded marks for this
comparison only; no input is modified. Each entry uses the same required
`elapsed_ms`, `label` and `observation` fields as a manual mark. Optional
`evidence_id` and `trigger_elapsed_ms` retain provenance:

```json
[
  {
    "elapsed_ms": 125000,
    "label": "BDE switching states",
    "observation": "PTC-Wohnen Off; MV-Abtau On",
    "evidence_id": "local-photo-reference",
    "trigger_elapsed_ms": 90000
  }
]
```

The example times are illustrative. Convert an actual photo/read time to the
recording's clock and document its uncertainty privately. A photo delivery time
provides only an approximate observation time. The BDE clock may differ from
the host clock.
References remain point-in-time observations and are never extended until the
next photo. Only changes within `--set-observation-window-ms` (default 5000)
of the **observation** time are listed, with signed time differences. The earlier
trigger is retained separately and never used to align the photo. References
outside the selected capture/window remain explicitly without raw context.
Each reference also lists at most the closest preceding and following actual
SET sample per full identity within the same time limit, so constant payloads
can be inspected without inventing an unchanged equipment state. When samples
share the reference timestamp, their order relative to the photo remains
unknown, even if the frame stream itself has a known order.
Temporal proximity confirms neither causation nor the meaning of a status bit;
an empty nearby-change list is not an unchanged/off equipment state.

Keep raw reports, reference sidecars and photos private. The tool opens no
equipment connection, sends no SET and does not change integration entities.

### Aligning recorded user observations

Manual captures can contain an `observations` list. Each entry has `elapsed_ms`,
`label` and `observation`, for example a label `BDE air selection` with text
`Auto` or `Manual level 3` in a suitable Eco mode. On the reference installation,
Comfort/Stove do not offer that choice; Eco Auto follows a weekly schedule.
These are unverified user statements, not decoded
equipment values. Use the same label and exact state text for every repetition;
the tool does not guess that differently spelled texts mean the same state.

```sh
uv run python -m tools.audit_observations diagnostics.json \
  --settle-ms 10000 --max-gap-ms 30000 \
  --output tmp/observations.json --report tmp/observations.md
```

The tool reuses the inventory parser and includes all supported complete
identities, not just production sensor data points. It opens no connection and
sends no queries. Outputs contain raw values and user text and belong in a
private location. Older captures without annotations produce no inferred
reference states.

Each label has an independent timeline. A state is assumed to hold from its
mark until the next mark with that label, or the end of the recording. Mark
every relevant change; an unmarked BDE change invalidates that reference
assumption. The initial `--settle-ms` (default 10 seconds) is excluded from each
interval to allow for observation and equipment update delays. This is a
configurable analysis parameter, not a measured reaction time. A first frame is
always a baseline, never a confirmed edge at the mark's timestamp.

Candidate comparison needs at least two different states, each recorded in
at least two reference intervals. Supporting intervals need at least two
valid frames of the identity and one frame in every bin of half the configured
`--max-gap-ms`. This conservatively bounds gaps between samples. The default
30 seconds is a configurable analysis limit, not a guaranteed protocol cadence.
Empty bins mean insufficient coverage; they do not distinguish silence from
missing traffic. The final, possibly shorter bin also needs a sample; this is
deliberately conservative and can mark an interval uncertain close to its end.
Unrelated traffic cannot make a missing identity fresh. A mark at the exact
recording end is retained with an empty remaining interval, without inventing
later frames.

The report ranks complete payloads and individual LSB-first bits that remain
constant within each supporting interval, repeat for the same reported state
and differ between all reported states. Bits can qualify when other parts of
their payload vary. A single valid contradictory sample rejects a proposed
mapping, including a sample in an otherwise sparsely covered interval. Missing
or insufficiently covered intervals remain listed as uncertain: a candidate
with enough other repetitions is marked `partial`, not fully repeatable.
Labels with insufficient repeated references produce no candidates.

`repeatable` means only a repeated correlation in this recording. It confirms
neither meaning nor causation and cannot identify Auto, heating, a valve or a
new sensor on its own. Review counterexamples in other captures and independent
BDE references before assigning semantics. Timestamps still refer to the TCP
chunk completing the frame. The tool cannot recover electrical bus timing or
compensate for delayed marking.


## Recorded QUERY and reply shapes

Use the existing QUERY audit to compare checksum-valid queries with reply forms
in one selected recording:

```sh
uv run python -m tools.audit_recorded_queries diagnostics.json \
  --output tmp/query-shapes.json
uv run python -m tools.audit_recorded_queries diagnostics.json --capture event \
  --event-index 0 --output tmp/event-query-shapes.json
```

`--capture manual` is the default; `--capture event` selects the latest retained
event unless an index is supplied. `--event-index` requires event selection.
The output must differ from the input. Full HA exports, capture wrappers and
bare manual captures use the same loader and framing/checksum rules as the
inventory tool. The command opens no connection and has no sender.

The report includes exported-byte coverage, query arguments and counts, exact
expected reply identities, observed counts/first/last times, and other groups
with the same DP but different headers or lengths. Its lookup table describes
38 previously recorded query/reply forms, not a universal protocol specification.
Unsupported query forms remain listed without inventing a reply length.
`not_observed` means the expected form was absent from this selected capture;
it is not proof that the device rejected an individual request.

| Recorded QUERY DP | Argument | Recorded controller reply payload bytes |
| --- | --- | --- |
| `0160` | 1 | 1 |
| `051C` | 1 | 4 |
| `0330` | 0 | 4 |
| `0178` | 6 | 12 |
| `02D6` | 20 | 40 |
| `02DF` | 28 | 112 |

These examples demonstrate why an argument cannot simply be converted to a byte
count. An exact reply shape occurring in the same recording is **co-occurrence**,
not a paired transaction, control readback or proof of the request's sender.
Replies can precede requests or occur several times. The tool does not assign
meaning, units, freshness, access rights or permission to transmit. In particular,
the counter blocks have [recorded counterexamples to alias mappings](DATA_POINTS.md#unmapped-reply-blocks).
Keep these raw reports private.

For a non-JSON binary file, the CLI retains its earlier candidate-list output
without inventing timestamps; event selection is unavailable for that input.
The Python `inventory(bytes)` helper also retains that candidate-scan API,
including checksum status. Unlike the new capture audit, this byte scan does
not establish frame boundaries for embedded patterns.

## Metadata replies and follow-up pages

Negative-response handling is an unreleased offline addition. It does not change
the integration's live receiver or add a transmission action.

```sh
uv run python -m tools.audit_metadata input.json --output tmp/metadata-audit.json
```

The original input format remains supported: a JSON mapping from `0033`, `0034`
and `0038` to one complete original hexadecimal response each. These must have
header `224000`, offset zero and equally sized uint16 columns. Its existing
output is unchanged. An optional `0039` response adds raw `unit_code` fields;
without it, no unit field is added to legacy rows.

For follow-up pages, use `proxon-metadata-pages-1` with ordered original frames.
The following is a **schematic format**, not a recording or executable fixture;
replace each placeholder with the complete original frame, including checksum,
and retain its actual TCP completion time relative to the recording start:

```json
{
  "format": "proxon-metadata-pages-1",
  "frames": [
    {"elapsed_ms": 0, "hex": "<original QUERY 108000, full ID 00000033, count 0100>"},
    {"elapsed_ms": 20, "hex": "<original RESPONSE 224000, full ID 00000033, 64 entries>"},
    {"elapsed_ms": 12000, "hex": "<original QUERY 108000, full ID 00400033, count 0100>"},
    {"elapsed_ms": 12020, "hex": "<original RESPONSE 224000, full ID 00400033, 64 entries>"},
    {"elapsed_ms": 24000, "hex": "<original QUERY 108000, full ID 00560033, count 0100>"},
    {"elapsed_ms": 24020, "hex": "<original RESPONSE 224000, full ID 00560033, 64 entries>"}
  ]
}
```

This example illustrates offsets **0, 64 and 86**, whose last two pages overlap.
Include the corresponding original `0034` and `0038` exchanges and optionally
`0039` exchanges at their actual positions in the same stream. Each record must
contain exactly one complete frame. Unrelated supported frames may remain in the
input. Metadata from other participants or unsupported shapes is rejected rather
than silently assigned to the controller. The format accepts at most 16,384 records and 16 MiB of hexadecimal input bytes.
It does not generate queries or transmit any bytes.

For an existing capture with original `chunks`, use the same JSON format with a
`chunks` array **instead of** `frames`. Chunks may contain multiple frames or split
one frame across several TCP reads; the existing inventory supplies frame boundaries
and original completion times. Bare captures, `capture` wrappers and Home Assistant
diagnostic `data.capture` wrappers can be audited directly:

```sh
uv run python -m tools.audit_metadata capture.json --capture --output tmp/metadata-audit.json
```

The source is read without modification, and output must use a different path.
This is not an importer for arbitrary ioBroker object/state exports. Such an export
needs explicit normalization to the documented schema when it actually retains
full original frames, selectors and timestamps. Aggregated values without those
sources cannot be turned into verified page exchanges; request the missing
originals instead of inventing request frames or times.

Supported metadata forms are QUERY header `108000`, payload `0100` (count **1**)
or `4000` (count **64**), RESPONSE header `224000` with 128 payload bytes, and
the narrowly recorded negative response `244000` with two payload bytes `0100`.
All refer to `0033`, `0034`, `0038` or `0039` and retain their complete register
ID, including the selector. The count-64 form, follow-up pages and negative
answers now have [original recorded evidence](METADATA_EVIDENCE.md) from the
[P 2H-L export](https://gist.github.com/markusmauch/3f1a431a55cc71830be21ca2fd0ba9e0).
Preserve the actual argument; do not convert count 1 to 64 just because a reply
contains 64 entries. Other request counts remain unsupported. An optional
`max_response_ms` input field changes the conservative pairing bound from its
1,000 ms default; it is not a measured bus latency or a retry policy. Preserve
equal TCP timestamps and original frame order. Do not synthesize timestamps to
claim independently timed pairs or combine different recordings into one stream.

The result includes source page indices and full IDs, raw hexadecimal DP/type/
mask/unit codes, identical-overlap merging, explicit missing half-open index
ranges, duplicate replies, unanswered queries, and separate `negative_responses`.
Each negative entry retains the DP, full register ID, offset, query and response
frame indices, receipt interval and uninterpreted `payload_hex`. The exchange
matcher requires a preceding supported QUERY with reversed endpoints and the
same full register ID, within the same inclusive response bound. A negative
answer consumes that candidate request; it does not add catalog entries or
become an unanswered query. Other type-4 shapes remain outside this association.
The code `0100` has no approved general error meaning.

Ambiguous requests, unmatched
responses, conflicting overlaps, invalid checksums and truncated frames are
errors. A required missing column or page makes
`required_columns_aligned_over_observed_extent` false; absent optional units are
reported separately. Missing values stay `null`, not zero. `observed_extent` is
only the greatest covered index plus one. **`catalog_length` remains `null` even
when every observed position is covered**; neither a timeout nor a 64-entry page
establishes the end of the catalog. Negative answers likewise cannot establish
catalog length: a request could exceed an allowed page range without describing
every available operating data point. A recording containing only matched
negative answers returns empty rows, zero observed extent and unaligned required
columns. No type, permission or physical unit is inferred from a code.

The existing parser now retains nonzero metadata offsets in full-ID group keys
such as `224000/0x00400033/128`. Offset-zero keys and the five-field frame
observation format are unchanged. Nonzero selectors also remain intact on the
recorded negative form, for example `244000/0x00640033/2`. Other frame families
still require zero reserved bytes. Original regression vectors now supplement
the synthetic paging and ambiguity cases. The P 2H-L recording covers 163
consistent positions across all four columns; known operating points are absent
from those lists, so this is not a complete catalog of all HESP data points.

For this source, use the last `RXRAW` chunk completing an answer as its receipt
time. The tool's later `RX` line marks the end of a fixed waiting window and must
not be used as the answer's reception time. Fixture times retain relative order
and intervals rounded to whole milliseconds. The documented 250 ms acquisition
window is not a proven minimum or bus coordination policy. See
[recorded evidence and boundaries](METADATA_EVIDENCE.md).

## Lüfterkennlinien vergleichen

`python -m tools.audit_fan_curves input.json --output result.json` vergleicht
vollständige Antworten auf `00D2`/`00D3` mit einer Liste von `00D7`-Antworten.
Die Ausgabe enthält ausschließlich numerische Kandidatenpositionen; sie ist
keine Erkennung der tatsächlichen Luftstufe. Eingabeformat, Belege und Grenzen
stehen in [FAN_CURVE_EVIDENCE.md](FAN_CURVE_EVIDENCE.md).

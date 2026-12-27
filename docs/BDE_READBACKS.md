# P2 panel readbacks

The P2 decoder observes direct responses to a BDE Comfort panel query.
These are occasional replies. Passive diagnostics never initiate queries.
A separately authorized [panel action](BDE_CONTROLS_UI.md) can read `0196`
for an Eco level change, or `019A` for intensive ventilation. It
never queries or writes `0192` or `019D`. The diagnostic snapshot alone
cannot establish the sender of a query or confirm a change.
A matching point number on another route, for example a controller
temperature or room module value, is a different observation.

All seven direct readings age from delivery to Home Assistant. Processing a
backlog cannot extend their 30-second lifetime. A reply split across reads
or delivered without a unique timestamp clears only that point in the
diagnostic snapshot. A complete reply following the fragment in the same
read can still qualify. Valid replies still count in the decoder statistics.
See the [HA delivery tests](../tests/test_bde_boost_delivery.py).

Before an action, HA checks direct mode (`0191`), target (`0194`),
boost (`019A`), demand (`019D`) and controller level (`0192`) against
their own regular reports. For example, a newer Comfort reply blocks an
apparent Eco winter result even if the user requested the displayed mode.
A split or ambiguous direct reply cannot confirm a setting. A separately
timed, later valid periodic report for that setting settles the discrepancy.
Expiry of the diagnostic field alone cannot authorize an action.
This [preflight check](../tests/test_bde_preflight_feedback.py) never
changes a regular sensor or grants permission to send.

During reservation and before a script consumes a completed action,
an ambiguous reply for a required setting also invalidates that step.
This applies even when the payload matches. Later clear feedback can
qualify a new request only. The previous journal entry stays intact.
See the [follow-up tests](../tests/test_bde_followup_feedback.py) and
[native HA check](../tools/check_p2_native.py).

Periodic input age includes time spent waiting for HA to process the
bytes. Fragmented packets keep the age of their first contributing
bytes. For a merged batch the oldest receipt limits cache lifetime,
without qualifying a direct response or a transmission slot.
See the [delivery tests](../tests/test_bde_sample_age.py).

## Operating mode

The direct panel reply `124000/0191/2` carries a little-endian uint16.
Only 2 (Eco winter) and 3 (Comfort) were observed on this route. The
diagnostic field `bde_mode_readback` contains `mode` and `age_seconds`
for less than 30 seconds. An unsupported value, disconnect or deselection
of the reference P2 clears the observation. Regular `118000/020A/2` reports
remain the source of the operating mode for all five modes.

Across 313 overlapping HA exports there were 17 distinct receipt times
for this reply. All ten Comfort replies and all seven Eco winter replies
agreed with the regular report on each side. The same point number on
`118007` is a separate raw observation. Neither it nor a successful mode
readback establishes whether stored PTC and active cooling permissions
survive the transition. See the [offline comparison and next checks](P2_CONTROL_QUALIFICATION.md#betriebsart-und-zentrale-freigaben)
in German.

## P2 intensive ventilation readback

On 26 December 2026 the reference P2 with BDE Comfort was in Comfort mode
during two manual on/off cycles. Three individual count-one queries to the
panel used the 1 → 1 route. The responses came from the initial off state,
the second active cycle and the final off state. The first manual transition
inserted an extra fan request into the periodic traffic, so the first
measurement stopped after the initial read. The panel remained connected.

| Observation | Before | Active | After |
| --- | --- | --- | --- |
| Panel response `124000/019A/1` | `00` | `01` | `00` |
| Panel flags `118000/01F8/4`, bit 6 | 0 | 1 | 0 |
| Requested level `118000/00E1/2` | 3 | 4 | 3 |
| Controller `224000/0208/4` | `1a100080` | `22100080` | `1a100080` |
| Both fan commands `224000/00D7/8` | 52 % | 100 % | 52 % |

The three responses occupy distinct positions in 8,146 checksum-valid frames
(118,823 bytes) in a continuous HA reception. The two records of the same
bus traffic agree. Returning to level 3 at the controller took about nine
seconds from the changed request in both cycles. That delay describes
`0208`. The discrete `019A` reads do not measure switch latency or time left.

In Home Assistant the existing binary sensor continues to follow bit 6 of
`01F8`. The [diagnostic observation](DIAGNOSTICS.md#intensivlüftung-am-bedienteil)
uses only an exact one-byte reply. A passive receiver may see the reply
without seeing its query. It cannot attribute the reply to its own request.
The optional switch requires a preset duration of 30 minutes and has
its own confirmation path. A separate test client made the direct queries
in these field observations. The Home Assistant control path has been
tested offline only.

## Preset and central target

On the reference P2, direct replies on route `124000` must match the
point, payload length and checksum. The decoder accepts only the following
values seen in the archived streams.

| Point | Payload | Distinct receipt times | Diagnostic field |
|---|---|---|---|
| `0195` | One byte, 30 minutes | 10 | `bde_boost_duration_readback.minutes` |
| `0194` | Little-endian float32, 20.5 or 21.0 °C | 6 | `bde_target_readback.temperature_c` |

Overlapping exports include repeated observations. Details of the
[offline comparison](P2_CONTROL_QUALIFICATION.md#dauer-und-restzeit) are in German.
The four-byte controller response on `224000/0195` has a different identity.
Neither panel observation qualifies the regular receiver, refreshes the
other value, changes the control limits or initiates a request. Each expires
independently after 30 seconds. A rejected payload clears its own observation.

The optional remaining time is an estimate based on the first regular ON
report during a confirmed HA start with a verified preset. A panel-only start
has no such confirmation. A missing rotation or inconsistent observations
discard the estimate. The integration never turns off the fan on a timer.
The central target continues to use the periodic `0227` value.

Each of the six distinct `0194` replies in Comfort agreed with the two
surrounding `0227` readings. The [comparison by mode](P2_CONTROL_QUALIFICATION.md#sollwerte-nach-betriebsart)
also includes older recordings with other periodic setpoints. Those values
do not establish writable limits or steps. Run
`python -m tools.audit_bde_modes --include-targets <export> …` locally
to include temperature levels. The default report omits them.

## P2 fan level readbacks

Seven saved receive streams from one P2 with BDE Comfort on 26 December 2026
contain 35 direct fan-level replies. Each stream also occurs byte for byte
in the corresponding Home Assistant capture. These are two views of the
same traffic. The decoder requires a valid checksum, identity `124000`
(response 1 → 1), the full point number and a two-byte little-endian value.

| Point | Meaning in these observations | Admitted values | Replies |
|---|---|---|---|
| `0192` | Last reported controller level (`0208`) | 2, 3, 4 | 13 |
| `019D` | Requested level (`00E1`), including intensive ventilation | 2, 3, 4 | 12 |
| `0196` | Stored Eco Winter fixed level | 2, 3 | 10 |

During a mode-only change from Comfort to Eco Winter and back, `0192` and
`019D` both stayed at 3. In Eco Winter all three points followed the fixed
selection 3 → 2 → 3. During stable Comfort boost, `0192` and `019D` went
from 3 to 4 and back while `0196` stayed at 3. One unanswered `0192` query
after boost yielded no sample. A separate later read confirmed 3.

The distinction between `0192` and `019D` comes from two additional boost
cycles. A separate test client changed only `019A` during these cycles.
Each pair below falls after the changed `00E1` request and `00D7` fan
commands but before the next `0208` report. Both orders of reading the
points gave the same result on switch-off.

| Cycle and edge | `00E1` | Last `0208` | Both fan commands | `0192` | `019D` | First reply | Reply gap |
|---|---|---|---|---|---|---|---|
| 1 on | 4 | 3 | 100 % | 3 | — | `0192` | — |
| 1 off | 3 | 4 | 52 % | 4 | 3 | `019D` | 301 ms |
| 2 on | 4 | 3 | 100 % | 3 | 4 | `019D` | 299 ms |
| 2 off | 3 | 4 | 52 % | 4 | 3 | `0192` | 299 ms |

The first switch-on had no `019D` query in the interval. No value was
filled in. In cycle 2 the request changed after about 3.5 s, the fan
commands after 3.8 s, the replies arrived at 4.3–4.6 s and the next
controller status arrived after 8.2 s. These are receive times for this
test. They do not measure physical fan speed or airflow.

The [diagnostic fields](DIAGNOSTICS.md#luftstufen-am-bedienteil) expire
independently after 30 seconds. They never supply missing regular telemetry.
No mapping for Auto, level 1, heating or cooling permission follows from
these observations. Other controller overrides and P2 variants need their
own evidence. The [ioBroker panel reader](https://github.com/mkneppe/ioBroker.proxon-hesp/blob/65ae6d697dd66aadff3074dbbc6146c8fcc2b467/src/main.ts#L1576-L1579)
provided the lead for `0196`.

### Stored choice and request comparison in the development build

The [offline audit](../tools/audit_bde_eco.py) of 313 overlapping HA exports
counts 19 distinct receipt times for `0196`. This wider sample overlaps the
streams above. Four replies were 2, fifteen were 3. In Eco winter, all ten
replies matched the preceding request. In Comfort, one of the nine replies
showed stored level 3 while both the request and the controller showed 4
with intensive ventilation active.

The optional stored-choice sensor and the selector's `stored_level` require a fresh
`0196` during the current Eco winter period. Responses from Comfort remain
visible in diagnostics only. The Eco selector itself reflects demand.
A request of 1 can also occur under a weekly
program. A request of 4 can occur with intensive ventilation off. Neither
identifies the saved menu choice. There is no inferred Auto option.

The optional comparison sensor requires the mode, request and last reported
level to be less than six seconds old at the receiver. A delayed return
to Eco winter with unchanged demand cannot restore a previous choice.
The [Eco delivery tests](../tests/test_bde_eco_delivery.py) cover both a
Comfort and a summer interval. The comparison excludes estimates, held values
and unknown status words. A different level is informational. Neither
sensor requests a read, grants control or changes a fan setting.

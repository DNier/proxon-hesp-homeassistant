# P2 panel readbacks

The P2 decoder observes direct responses to a BDE Comfort panel query.
These are occasional replies. Passive diagnostics never initiate queries.
A separately authorized [panel action](BDE_CONTROLS_UI.md) can read `0196`
for a mode or Eco level change, or `019A` for intensive ventilation. It
never queries or writes `0192` or `019D`. The diagnostic snapshot alone
cannot establish the sender of a query or confirm a change.
A matching point number on another route, for example a controller
temperature or room module value, is a different observation.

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

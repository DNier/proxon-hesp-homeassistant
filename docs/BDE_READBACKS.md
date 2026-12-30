# P2 panel readbacks

> See [current controls from 1.0.0rc3](P2_CONTROL.md), [Eco](BDE_ECO.md) and [boost](BDE_BOOST.md). The following reference describes earlier releases.

The P2 decoder observes direct responses to a BDE Comfort panel query.
These are occasional replies. Passive diagnostics never initiate queries.
A separately authorized [panel action](BDE_CONTROLS_UI.md) can read `0196`
for an Eco level change, or `019A` for intensive ventilation. Manual
queries also cover the mode (`0191`) and boost preset (`0195`). HA
never queries or writes `0192` or `019D`. The diagnostic snapshot alone
cannot establish the sender of a query or confirm a change.
A matching point number on another route, for example a controller
temperature or room module value, is a different observation.

With the mode grant and access to the mode selector, call
`proxon_hesp.read_bde_mode` with the P2 `config_entry_id`. The response
keeps the regular `mode` from `020A` separate from the direct `raw_0191`
word. Only 2 and 3 have verified direct meanings in `readback_mode`.
Other words leave that field null. The regular mode must remain stable.
A known conflicting reply fails the comparison. Neither a match nor an
unmapped code provides evidence of permission retention across transitions.

All direct readings age from delivery to Home Assistant. Processing a
backlog cannot extend their 30-second lifetime. A reply split across reads
or delivered without a unique timestamp clears only that point in the
diagnostic snapshot. A complete reply following the fragment in the same
read can still qualify. After reselecting the reference panel, only new
deliveries qualify. An older delivery cannot restore a value cleared by a
later one, even if HA processes the older reply last. Valid replies still
count in the decoder statistics.
See the [HA delivery tests](../tests/test_bde_boost_delivery.py).

Before an action, HA checks direct mode (`0191`), target (`0194`),
boost (`019A`), demand (`019D`) and controller level (`0192`) against
their own regular reports. For example, a newer Comfort reply blocks an
apparent Eco winter result even if the user requested the displayed mode.
A split or ambiguous direct reply cannot confirm a setting. A separately
timed, later valid periodic report for that setting settles the discrepancy.
If two direct answers disagree before that report, a third answer matching
the old state cannot settle it. A mode conflict also hides the panel options
until the next independently timed, valid `020A`.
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

## Heat-element permission in Comfort

On the reference P2 at level 3, 21 °C and compressor standstill, an external
client changed only `023F`. After each empty `13C000/023F` acknowledgement,
it read `124000/023F/2` and `124000/028F/2` separately. Both followed
Yes → No → Yes. All 13 cyclic cooling reports stayed at Yes. The two
responses after No also served as the baseline for restoration.

The [offline comparison](P2_CONTROL_QUALIFICATION.md#wärmeelementfreigabe-in-komfort)
requires both new responses to match. The [ioBroker implementation by
Martin Kneppe](https://github.com/mkneppe/ioBroker.proxon-hesp/commit/aa053bee0afd845acdb07de31fe284065e5632bc)
also targets `023F`. Only the two-byte little-endian values 0 and 1
qualify here. An acknowledgement alone cannot establish the setting.
The passive HA diagnostic `bde_ptc_pair` records agreement at readback
time only. From 0.21.0 the optional [HA switch](BDE_CONTROLS_UI.md#heating-elements-in-comfort)
checks a complete panel comparison before and after the single `023F` SET.
The two direct readbacks immediately after SET are separate from that final
comparison. This HA sequence has only been exercised in simulation.
The [offline planner](../tests/test_ptc_mode_confirmation.py) checks the
connection and the exact start of the write cycle against the two replies.
It still requires an independent panel snapshot. The periodic `022C` value
can expose a conflict but cannot supply the missing cooling selection.
The reviewed pair applies only at the exact next trigger in the matching
Comfort context. A [simulated combined trace](../tests/test_ptc_panel_trace.py)
adds separate mode and cooling replies before and after the change.
No single original recording contains all these direct observations.
The trial did not establish writes to `028F`, physical heater output,
retention after a restart or behavior in other modes.

## Cooling selection in Comfort

**Version 0.19.1.** The cooling selection adds an eighth
direct reply to diagnostics. The accompanying periodic report is separate.

On the reference P2, changing only the cooling selection in Comfort
produced 1 → 0 → 1 on both the direct `124000/022A/2` reply and periodic
`118000/022C/2` report. The four-byte `118000/022A/4` is unrelated.
Only the two little-endian words `0100` and `0000` qualify.

The passive [comparison](../custom_components/proxon_hesp/cooling_observation.py)
requires two consecutive matching Comfort reports around the direct reply.
The [diagnostic snapshot](DIAGNOSTICS.md#kühlfreigabe-in-komfort) retains
the two observations separately. The comparison alone cannot establish
the selection. `reply_window_confirmed` additionally requires three consecutive,
individually timed deliveries with valid checksums. The `022A` reply must follow
the regular `02D9` response by less than 60 ms. The next request must be
`02DF`, 66–100 ms after the trigger and at least 12 ms after the reply.
An intervening retry, a late close or bundled packets leave the selection
unknown. The entire exchange must fit between the preceding `022C` and
the following `020A` on each available timeline. A valid reply window alone
cannot establish the selection. This receive-only check never reserves
a transmit window. In Eco winter
both words were zero even though the panel offered no cooling choice.
Persistence across modes, compressor activity and PTC permission cannot
be inferred from this comparison. It authorizes no commands.
[Replay and rejection cases](../tests/test_bde_cooling_observation.py)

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
point, payload length and checksum. The initial archived streams contained
the following values. The later HA trial is described below.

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
The central target continues to use the periodic `0227` value. In 0.20.0
an isolated direct `0194` reply also updates the [comparison attributes](BDE_CONTROLS_UI.md#central-target-comparison)
immediately. A second direct reply on the same point in one delivery
withdraws the displayed comparison or preset until a fresh reply arrives.
The `0195` menu covers 30 to 120 in steps of five. A matching but unverified
code is displayed separately, without treating it as a valid duration.

The action `proxon_hesp.read_bde_boost_preset` takes a `config_entry_id`.
It requires the P2 boost grant and access to the enabled switch. In Comfort
with stable demand for level 3 (4 during boost), even while heating,
it queries `0195` once. The result includes `mode`, `active` and `raw_0195`.
An isolated reply to this request supplies `preset_readback_minutes`
for a valid menu value. Passive decoding accepts 30 and 35 minutes. In the
[separate HA trial](P2_CONTROL_QUALIFICATION.md#vorwahl-über-home-assistant-am-30-dezember-2026)
the panel returned `0x23` after the change and again before restoration.
Other unsolicited menu values supply only `unconfirmed_preset_code`.
A late or ambiguous reply fails the action, even with a cached preset.
This read sends no SET and cannot start or extend a countdown.

Version 0.19.1 also compares the last preset before a
start, the last one during that run and the last one before the next
start. Save the [comparison](DIAGNOSTICS.md#vorwahl-über-zwei-starts-vergleichen)
during the second run. Its end replaces the previous pair. Conflicting
replies in one delivery cannot establish a preset. Unconfirmed codes
carry no unit and cannot start a countdown.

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

### Stored choice and request comparison

The [offline audit](../tools/audit_bde_eco.py) of 313 overlapping HA exports
counts 19 distinct receipt times for `0196`. This wider sample overlaps the
streams above. Four replies were 2, fifteen were 3. In Eco winter, all ten
replies matched the preceding request. In Comfort, one of the nine replies
showed stored level 3 while both the request and the controller showed 4
with intensive ventilation active.

In 0.22.0 the optional stored-choice sensor and the selector's `stored_level`
require a fresh `0196` in the current Eco mode (winter or summer).
The action `proxon_hesp.read_bde_eco_level` reads this point once. Responses from Comfort remain
visible in diagnostics only. The Eco selector itself reflects demand.
Version 0.19.1 also checks [receipt order](../tests/test_fan_receipt_order.py).
A late reply from before a mode change cannot establish a comparison in the
new mode. Only a fresh, complete and valid `01F8` can separate two regular
requests for the same level. Otherwise the stored choice loses confirmation.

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

# Reproducing the T300 ESPHome reference request plan

This is an offline source-execution check. It does not open a gateway, run a
Home Assistant service, flash an ESP32 or test a T300. See the separate
[field observations and stop criteria (German)](T300.md#zeitweiser-bedienausfall)
before running a supervised appliance test.

## Pinned inputs

- [`steuerlexi/proxon-t300-esphome`](https://github.com/steuerlexi/proxon-t300-esphome/tree/074af63b6e975bf26c7a71a1c0127bb3b06e6e6d),
  commit `074af63b6e975bf26c7a71a1c0127bb3b06e6e6d`.
  The configuration Git blob is `cf8683bed0d0fae716f5bf466101a7963881da7b`.
- [ESPHome 2026.5.0](https://github.com/esphome/esphome/tree/15c546b80957bcef701c89eeab4742cac091c765),
  commit `15c546b80957bcef701c89eeab4742cac091c765`.
  This is a fixed comparison version contemporary with the reference. Its
  selection does not establish the author's actual firmware build.

The reference README names ESPHome 2026.5+, while the YAML only specifies a
2025.6.0 minimum. Neither pins an exact author build. The YAML comment says that
`register_count: 1` produces single-register requests. The pinned runtime does
not implement that interpretation: a sensor's word count and the merged read
range's word count are separate quantities.

## Executed result

The host check executes the unmodified C++ constructors for sensor, binary
sensor, number and switch items, `SensorItem::get_register_size()`, the original
`SensorItemsComparator`, `create_register_ranges_()` and the controller's
`update()` iteration. The Modbus read-function mapping is also extracted from
the pinned source. All reference offsets, skip counts and response-size
settings use their checked defaults.

| Request order | Function | Zero-based start | Word count | Inclusive range |
| --- | --- | --- | --- | --- |
| 1 | FC03 | 0 | 4 | H0–H3 |
| 2 | FC03 | 9 | 2 | H9–H10 |
| 3 | FC03 | 25 | 1 | H25 |
| 4 | FC04 | 11 | 6 | I11–I16 |
| 5 | FC04 | 23 | 6 | I23–I28 |
| 6 | FC04 | 38 | 1 | I38 |
| 7 | FC04 | 59 | 2 | I59–I60 |

All 22 configured Modbus items map to their original word in these seven ranges.
The report checks each item's function, range start, byte offset and two-byte
size. Holding and input registers remain different identities even when their
numeric addresses match.

Two additional executions test the relevant control branches using the same
unmodified upstream implementation:

- Setting `force_new_range=true` on all 22 items produces 22 one-word ranges.
  The unmodified reference does not set that flag.
- Two items interpreting the same input word share one request while retaining
  two verified item bindings. The original comparator's pointer tie-break and
  the runtime's same-word reuse branch remain active.

The expected range list is checked **after** executing the upstream function;
it is not substituted for that function or calculated by our runtime planner.
Source and generated-host SHA-256 fingerprints, native stdout and every item
binding are included in the resulting JSON.

## Running the check

Provide two external source checkouts and a C++17 host compiler, for example
`clang++` or `g++`. The tool contains no network access or automatic dependency
download. A checkout can be obtained separately:

```sh
git clone https://github.com/esphome/esphome.git external-esphome
git -C external-esphome checkout --detach 15c546b80957bcef701c89eeab4742cac091c765
git clone https://github.com/steuerlexi/proxon-t300-esphome.git external-t300
git -C external-t300 checkout --detach 074af63b6e975bf26c7a71a1c0127bb3b06e6e6d
uv run python tools/check_t300_esphome_reference.py \
  --esphome-source external-esphome \
  --reference-config external-t300/proxon-t300.yaml \
  --compiler clang++ \
  --output grouping-proof.json
```

The output must be a new file. Changed reference bytes or changed required
ESPHome sources fail before compilation. The tool accepts `!secret` as a literal
placeholder and never resolves it; YAML Python-object tags are not enabled.

The helper extracts GPLv3 C++ only from the caller-supplied external ESPHome
checkout into a temporary local translation unit. It does not bundle upstream
C++ in this MIT project, publish the temporary executable or copy the reference
YAML into the integration. Consult [ESPHome's license](https://github.com/esphome/esphome/blob/15c546b80957bcef701c89eeab4742cac091c765/LICENSE)
when handling or distributing those external artifacts.

## Proof boundary and timing

The host substitutes empty platform bases, publication callbacks and request
collection. It exercises range construction and ordered iteration, not the
complete firmware, UART scheduler, serial transceiver, actual author build or a
physical device response. A successful host result does not prove that our
T300 firmware supports block reads.

The reference uses 19200 baud, 8E1, unit 20 and a 30-second update interval. Its
ESPHome 2026.5.0 Modbus schema defaults to 250 ms send wait and 100 ms turnaround;
its controller defaults to no extra command throttle. Those settings are
framework timing semantics. A TCP gateway round-trip timeout and a Python
inter-request pause must be reported separately rather than described as
identical electrical timing.

The reference's retry, write and retained-state availability behavior are not
part of this offline grouping proof. A bounded read-only appliance comparison
must preserve the integration's durable write guard and user identities, issue
no writes, keep additional diagnostic queries disabled and never repeat a
request. Since 0.17.2b8 a cycle without a valid answer fails on its own; three
consecutive failed cycles latch the stop by default. Invalid replies, failed
transport cleanup and failed lifecycle callbacks latch immediately, retaining
the original read error and transport-fault flags in diagnostics. The saved
stop remains set even if final cleanup also fails.

From 0.17.2b10, if the gateway is unreachable before the first register read,
Home Assistant can retry setup after clean connection teardown. The integration
never repeats a Modbus request during this step. An existing saved stop still
prevents the entry from contacting the gateway.

The read-only reference profile supports automatic recovery when
`t300_reference_recovery` is enabled. Active captures and unresolved commands
pause recovery in this profile. The [combined profile](T300_WRITE_ACCEPTANCE.md#combined-controls-since-0172b16)
always enables read recovery, including during a capture or while a command
is unresolved. Recovery never replays or resolves a write.

After timeouts or connection failures the coordinator requests another read
after 30, 60, 120, 240 and then 300 seconds. An early refresh cannot initiate
traffic or extend the deadline. After a failed first read, HA schedules setup
again using its own timing. A disabled entry or a saved stop still takes
precedence. Only a complete cycle restores sensor availability. This recovery
policy is independent of the ESPHome register grouping proof.

The runtime checks read package metadata and hash library files in a worker
before each connection. A failed check prevents client creation.

The eight most recent counted failures in `stop_rule.recent_cycle_failures`
include the failed block, host-side start time, duration and I/O state when
available. A failed link reopen has stage `reference_link` and no register
address. The last complete poll remains available separately. A complete
cycle also re-enables logging of the first read error of the next outage.

Two host-side journals of the reference installation showed longer API durations
clustered around full UTC minutes. The longer journal recorded seven timeouts
in 13.7 hours, each
followed by a successful API read. These host-side time brackets include work
outside the SDK's internal response wait. Successful calls exceeding the
configured 2 s response timeout do not prove an event-loop stall or exclude
controller/gateway delay. No wire timestamps were recorded, so the location of
that delay remains open.

The 250 ms threshold now only records slow successful API calls; the SDK's
response timeout is 2 s, and reads within seconds 57 to 3 wait until second 3.
The journals used single-register requests and do not establish the failure
rate or mean test duration of the new block plan. A separate supervised
five-minute test on one T300 running firmware `0038` completed ten block
cycles with no failed reads. The panel responded to ESC when checked.
The test did not exercise recovery after a failed cycle or establish that
the earlier loss of local control has been resolved.

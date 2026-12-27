# HESP checksum: reconstructed byte recurrence

Developer documentation · English. [Deutsche Nutzerdokumentation](../README.md#dokumentation).

Implemented checksum derivation for the supported HESP message shapes.

## Algorithm

Start with the 16-bit state `0xFFFF`. For every message byte, in wire order:

1. XOR the byte into the low eight state bits.
2. Apply the fixed linear transformation T to the entire 16-bit state.

The final state is transmitted as two little-endian bytes. Those bytes are not
part of the input. T is stored as 16 columns (`BYTE_TRANSFORM`); applying T means
XORing column i for each set state bit i. This is a constant-size algorithm for
all supported message lengths, not a table of observed payloads or checksums.
The same transform is equivalent to 16 reflected CRC shifts with polynomial
`0x8048` (normal form `0x1201`) after each byte, with seed `0xFFFF` and no final
XOR. This is 16 shifts per byte rather than the usual eight: equivalently, feed
each byte followed by a zero byte into that reflected recurrence. It is not a
claim of a named catalogue CRC variant.

This explicit parametrization was proposed by Martin (`mkneppe`) in
[upstream PR #2](https://github.com/markusmauch/proxon-hesp/pull/2).
It was independently compared with all 65,536 possible input states of the
existing linear transform and with 2,064 messages spanning its supported length
range; there was no difference. The production checksum implementation is
unchanged. A basis-column regression and the retained wire vectors check the
correspondence without replacing the independent derivation below.

## Independent derivation

Source: [Markus Mauch's protocol reference](https://markusmauch.github.io/proxon-hesp/protokoll/#modell-in-tabellenform),
CC BY 4.0. The public contributions V[16] through V[43] suffice.

Assume a shared linear byte step. Then T(V[e]) = V[e+8]. The 20 equations
for e=16..35 have input rank 16, are consistent, and determine T uniquely.
The inverse also has rank 16. Reversing T over the published query
`10800060010000040100` with checksum `0xE149` yields the initial state `0xFFFF`.
No checksum from the private captures is needed for either result.

Reproduce with `uv run python -m tools.derive_checksum`.
The helper checks rank, conflicts, invertibility, the derived columns and seed.
This is a uniquely solved transform *under the byte recurrence assumption*;
the independent captures provide evidence that the assumption describes HESP.

The old short-frame contribution table had correlated/free contributions
absorbed into its particular solution. Extending that solution by setting missing
entries to zero would be invalid. The byte recurrence removes that limitation
and restores an explicit initial state. This explains why fitting each long
frame independently previously remained underdetermined.

## Validation against recordings

Six complete JSON captures were scanned for observed node/type headers
108000, 118000, 224000, 234000, zero reserved bytes and even nibble lengths.
All 11,599 complete candidates have matching checksums; zero mismatches.
Observed payload sizes: 0, 1, 2, 4, 8, 12, 16, 22, 40 and 112 bytes.
This count is a header-candidate scan, not a claim of parsing every bus byte.
The repeated frames are not 11,599 independent payloads; unique counts per
capture are included in CHECKSUM_VALIDATION.json.

The newest recording, previously held out from the empirical affine models,
contributes 2,173 matches, including 24 actual-speed responses (0x00C9)
and 24 temperature blocks (0x03B7). Neither this recording nor the older
private captures was used to fit the final recurrence. The public table and
one public short-frame example alone determine it.

Run `uv run python -m tools.validate_checksum_captures CAPTURE... --output REPORT`.
Reports omit raw frames, private paths, network identifiers and video metadata.
Original captures and video remain local and outside the repository.

Ten fixed wire examples from the first and newest recordings test filter,
clock/date raw values, fan responses and temperature blocks. Expected checksums
are copied from the wire. Every individual bit of each example, including the
checksum bytes, is flipped and must fail verification. Existing decoder tests
continue to cover stream splitting, corruption recovery, value bounds and nodes.
The test suite includes these checks; see [contributing](../CONTRIBUTING.md)
for the current verification commands.

Additional public metadata replies independently validate 128-byte payloads
(138-byte frames). Their original wire checksums and single-bit corruption tests
are in `tests/test_metadata_recordings.py`; provenance and framing restrictions
are documented in [METADATA_EVIDENCE.md](METADATA_EVIDENCE.md).
These examples were not used to fit the recurrence.

## Production boundary

The checksum function accepts message sizes 8..136 bytes, spanning the observed
headers and maximum payload. Outside that bound it returns None. Intermediate
lengths use the same recurrence but were not all observed individually.

The receiver precomputes the low and high byte contributions from the
same sixteen columns once at import. Each update combines those two entries
by XOR. The two independent timing checks and the telemetry decoder still
validate each message. [Regression tests](../tests/test_checksum.py)
compare all 65,536 mixed words against the former bitwise loop, all
supported message lengths against the reference columns and recorded
checksums against the bytes on the wire.

The decoder's existing data-point, node, length and semantic allowlists remain
in force. Correct checksum validation does not alone authorize a new sensor or
an active query. Calendar, speed, temperature and switching-state interpretations
have their own evidence and bounds in [data points](DATA_POINTS.md). The explicit
[device-time correction](CLOCK_SYNC.md) is separate from checksum analysis.
Describing this recurrence or inspecting candidate addresses introduces no
additional sender, automatic read query or control operation.

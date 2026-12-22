# Attribution

The checksum byte transform in
`custom_components/proxon_hesp/hesp/checksum.py`, the reference contributions in
`tools/derive_checksum.py`, and the protocol/data-point
interpretation are adapted from Markus Mauch's PROXON HESP documentation:

- https://github.com/markusmauch/proxon-hesp
- https://markusmauch.github.io/proxon-hesp/protokoll/
- https://markusmauch.github.io/proxon-hesp/dp-referenz/

Source material: © 2026 Markus Mauch, CC BY 4.0:
https://creativecommons.org/licenses/by/4.0/

Changes: a fixed invertible byte transform and initial state were reconstructed
from the published bit contributions and example query; independent recorded
frames validate short and long messages. See docs/CHECKSUM_ALGORITHM.md.
Stream extraction and telemetry are passive. The optional device-time feature
sends a calendar correction over the existing connection. It does not expose a
general bus sender or frame encoder. This implementation is independent and is
not endorsed by Markus Mauch or the equipment manufacturer.

Original project code is licensed under the MIT License; see LICENSE.
The adapted source material identified above remains subject to CC BY 4.0.
The MIT License does not replace those attribution and license obligations.

Service-setting meanings are corroborated with Mannheim68199's public
PROXON HESP ESP32 data-point table and service-app photograph at commit
`2ef75eb99d663f1aabb6bdd121e46cb2b5ee94a5`:
https://github.com/Mannheim68199/proxon-hesp-esp32/tree/2ef75eb99d663f1aabb6bdd121e46cb2b5ee94a5
The photograph is referenced, not redistributed. No license or manufacturer
endorsement of that source is inferred. See docs/SERVICE_SETTINGS_EVIDENCE.md.

## Additional protocol evidence

Martin (`mkneppe`) proposed explicit CRC parameters and packed source/destination
header fields in:

- https://github.com/markusmauch/proxon-hesp/pull/2
- https://github.com/DNier/proxon-hesp-homeassistant/discussions/2#discussioncomment-19475847

The reviewed proposal is pinned to commit
`f7600bdfffe675e00d5fa86d659fe58fde60393b` in `mkneppe/proxon-hesp`.
CRC equivalence was independently checked against the existing byte transform.
The address interpretation is used only by offline analysis and does not assign
hardware roles or widen production mappings. See docs/ADDRESS_EVIDENCE.md.

Markus Mauch supplied additional original P 2H-L wire evidence in:

- https://github.com/markusmauch/proxon-hesp/pull/2#issuecomment-7196275110
- https://gist.github.com/markusmauch/3f1a431a55cc71830be21ca2fd0ba9e0/ba888e35a475906bf6cf9070eed2edf697b66f83

Selected original QUERY/RESPONSE and type-4 frames are retained in
`tests/fixtures/metadata_pages_recorded.json`; selected complete controller
replies are retained in `tests/fixtures/controller_catalog_frames.json`.
`tests/fixtures/panel_modes_recorded.json` retains selected original July
mode/confirmation and raw-state frames in source order, without timestamps.
Changes to presentation: fixture wrappers and source labels were added, the
metadata time origin was removed and relative TX/frame-completion times were
quantized to whole milliseconds. Original frame bytes and recorded checksums
are unchanged. Full logs, adapter paths, device clock values and household
wall-clock histories are not copied into these fixtures. The accompanying
offline interpretation does not establish control rights or widen runtime
entities. See docs/METADATA_EVIDENCE.md and docs/CONTROL_EVIDENCE.md.

The reported long-term sole-master setup and its remaining questions are
referenced from:

- https://github.com/markusmauch/proxon-hesp/issues/1#issuecomment-7196777234
- https://github.com/markusmauch/proxon-hesp/blob/0eb5a2a33234893a8fafdbfae56ade6f0c510da4/docs/anlage.md
- https://github.com/markusmauch/proxon-hesp/blob/0eb5a2a33234893a8fafdbfae56ade6f0c510da4/docs/offene-punkte.md

These author observations are summarized alongside counterevidence from the
original BDE recording; no master implementation is included.

## T300 register references

The separate T300 profile's register addresses, field meanings and scaling refer
to `zathras777/t300`, pinned to commit
`d24b5c1aa241a7b3d5f0acadceb9023ab4309aa8`:

- https://github.com/zathras777/t300/blob/d24b5c1aa241a7b3d5f0acadceb9023ab4309aa8/t300.py
- https://github.com/zathras777/t300/blob/d24b5c1aa241a7b3d5f0acadceb9023ab4309aa8/registers.md

These are references for the register mapping. The integration uses Home
Assistant's shared Modbus API for its own read-only implementation; no source
files or register-list documents from that repository are bundled. See
docs/T300.md for the supported firmware profile and interpretation limits.

## T300 reference request strategy

The optional reference request set is derived from the register configuration
published by steuerlexi at commit `074af63b6e975bf26c7a71a1c0127bb3b06e6e6d`:
https://github.com/steuerlexi/proxon-t300-esphome/blob/074af63b6e975bf26c7a71a1c0127bb3b06e6e6d/proxon-t300.yaml

The factual register addresses and request grouping inform our independent
read-only implementation; the source YAML and its entity labels are not bundled.
`tools/check_t300_esphome_reference.py` verifies grouping by temporarily compiling
unchanged code from an external pinned ESPHome 2026.5.0 source tree. ESPHome's
GPLv3 source remains external and is not included in this project's MIT code.
See docs/T300_ESPHOME_REFERENCE.md for exact sources and reproduction limits.

## Diagnostic ideas

[Olf1337/ha-proxon-control 2.1.0](https://github.com/Olf1337/ha-proxon-control/releases/tag/v2.1.0)
inspired the [comparison of settings across reading gaps](https://github.com/Olf1337/ha-proxon-control/blob/v2.1.0/custom_components/proxon_control/outage.py)
and the [day and night comparison for fresh air](https://github.com/Olf1337/ha-proxon-control/blob/v2.1.0/custom_components/proxon_control/outdoor_check.py),
including the initial time and temperature thresholds. PROXON HESP uses its
own implementation with passive HESP data, a selected temperature sensor and
the direct T300 block readings.

## Logo

The supplied PROXON logo in `custom_components/proxon_hesp/brand/` is used
to identify the integration. It is not licensed under the project MIT License.
All rights in the logo remain with its respective rights holders. Its use does
not imply manufacturer endorsement of this independent integration.

In correspondence with the project, Zimmermann did not grant permission for use
of the logo in GitHub, Home Assistant, HACS or comparable public projects. The
absence of an explicit removal request is not represented as consent. This
notice does not take a position on whether the specific use is legally
permitted. See docs/MANUFACTURER_INFORMATION.md for the scope of the response.

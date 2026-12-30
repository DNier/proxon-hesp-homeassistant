# P2 Eco fan selection

In Eco Winter and Eco Summer, the Home Assistant selector shows the
requested fan level. The panel's saved choice and the controller's actual
level are separate observations. For example, a request for level 1 can
coexist with controller level 3 during heating.

With the Eco control permission, run `proxon_hesp.read_bde_eco_level` with
the P2 `config_entry_id` for one read. The panel can also answer in Comfort,
where manual level selection is unavailable. The numeric value alone
cannot distinguish a scheduled level from a fixed selection. Keep
intensive ventilation off.

| Response field | Meaning |
| --- | --- |
| `mode` | Operating mode during this read |
| `raw_0196` | Unsigned little-endian word from the direct panel reply |
| `stored_level` | Numeric 0196 value 1–4, otherwise null |
| `requested_level` | Request in the current mode, including Comfort |
| `controller_level` | Independently observed controller level, if available |

A Comfort read cannot enable the Eco control or confirm a later Eco write.
Changing modes discards the previous comparison. The panel's weekly
programme can request the same level as a fixed selection. There is no
separate Auto option in Home Assistant. For scheduled changes, use a
Home Assistant automation to select levels 1–4 in either Eco mode.
The integration does not edit the panel's weekly programme.

A fixed selection needs a fresh matching `0196` before the single SET, an
acknowledgement, a matching panel readback and the new request on `00E1`.
A fixed 4 does not start intensive ventilation. A running compressor may
modulate. A change of setpoint, compressor start or stop, a conflicting
panel selection, boost activation or mode change interrupts the operation.
Home Assistant never automatically repeats an interrupted SET.

The [Home Assistant replays](../tests/test_bde_eco_action_ha.py) cover both
Eco modes and all four levels with synthetic frames. The
[device measurements](BDE_READBACKS.md#stored-choice-and-request-comparison)
cover a smaller set of combinations.

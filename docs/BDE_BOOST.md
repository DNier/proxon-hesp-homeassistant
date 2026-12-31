# Intensive ventilation on the reference P2

In the P2 control options, a single permission enables the Comfort switch
and the preset number. Both are available to automations. Use the switch
to start or stop ventilation. Changing the number leaves the switch alone.

## Set a duration

1. In Comfort, wait for the automatic reading or run
   `proxon_hesp.read_bde_boost_preset` for the P2 entry. The manual action
   requires control of the enabled boost switch.
2. Select **30 to 120 minutes in five-minute steps**. With automatic
   reads enabled, the last confirmed preset can stay visible for up to
   five minutes while connected, even when boost is off. A manual reading
   alone expires after 30 seconds.
3. Check the panel. Home Assistant reads the previous value again, writes
   only `0195` once and requires both an acknowledgement and an exact new
   readback. A different starting value cancels the change.

If confirmation fails after dispatch, inspect the panel and repeat the
**read** action. A fresh response clears the interlock and records the
observed value. The original write remains unconfirmed and is never retried.

## Heating in Comfort

A running compressor can change the panel's status word. For valve word
`27000000`, the level 3 check also recognises `1a130080` and `1a930080`,
and level 4 recognises `22930080`. Both fan drives and the boost flag
must agree with the level. A valve change or compressor start or stop
during the command interrupts the exchange.

## What the timer means

Switching reads the preset and the previous switch state before changing
`019A`. A confirmed start uses the first regular ON report as the beginning
of the estimate. A new preset during a run leaves that start duration intact.
Missing or contradictory feedback can invalidate the estimate. Only a
reported stop sets the remaining time to zero. HA sends no timed stop.

## Evidence and limits

The initial P2 recordings contain ten distinct one-byte `124000/0195` replies,
all `0x1e` (30). The [panel menu and field observations](P2_CONTROL_QUALIFICATION.md#dauer-und-restzeit)
support the menu range. The integration interprets a solicited, isolated
one-byte menu value as minutes. Passive reception accepts 30 (`0x1e`) and
35 (`0x23`) after the HA comparison below. Other unsolicited menu codes
remain unconfirmed candidates.
The four-byte `224000/0195` response is unrelated.

With the local timing fix after 1.0.0, Home Assistant changed the preset
from 30 to 35 minutes and back on the reference P2. Each change received
an acknowledgement and an independent one-byte readback. Boost stayed off.
The [field record](P2_CONTROL_QUALIFICATION.md#vorwahl-über-home-assistant-am-30-dezember-2026)
also documents a withheld command before restoration. Other durations
and switching during compressor operation have been [tested in simulation](../tests/test_bde_preset.py).
The controller must maintain the same temperature target and compressor
run state throughout a change. Comparison of the new settings and actual
automatic stop times with the panel is still pending.

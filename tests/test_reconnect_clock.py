"""HA reconnect clock switch with synthetic TCP streams, calendar and journal."""

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.proxon_hesp import coordinator, p2_clock
from custom_components.proxon_hesp.const import (
    CONF_AUTO_CLOCK_SYNC,
    CONF_EVENT_CAPTURE,
    CONF_P2_REFERENCE_DISPLAY,
    CONF_RECONNECT_CLOCK_SYNC,
    DOMAIN,
    PROFILE,
)
from custom_components.proxon_hesp.diagnostics import async_get_config_entry_diagnostics
from custom_components.proxon_hesp.hesp.calendar import calendar_frame, calendar_payload
from custom_components.proxon_hesp.hesp.transport import ReceiptReader
from tests.test_auto_clock_sync import BERLIN_SPRING, calendar_response, fire_time, turn

ZONE = ZoneInfo("Europe/Berlin")
# One receipt at +1, reconnect at +301, second sample at +305 (04:15 local).
START = BERLIN_SPRING - timedelta(seconds=305)


class Gateway:
    def __init__(self, hass, freezer, start):
        self.hass = hass
        self.freezer = freezer
        self.start = start
        self.writers = []
        self.bootstrap = True
        self.move(0)

    def move(self, seconds):
        self.seconds = seconds
        self.now = self.start + timedelta(seconds=seconds)
        self.freezer.move_to(self.now)

    def calendar(self, offset=-3, *, wrong_day=False):
        device = self.now.astimezone(ZONE) + timedelta(minutes=offset)
        payload = bytearray(calendar_payload(device))
        if wrong_day:
            payload[1] ^= 0x08
        return calendar_response(bytes(payload))

    async def connect(self, host, port):
        assert (host, port) == ("synthetic.invalid", 4196)
        reader = self.reader = ReceiptReader()
        if self.bootstrap:
            reader.feed_data(self.calendar())
            self.bootstrap = False
        writer = MagicMock()
        writer.is_closing.return_value = False
        writer.wait_closed = AsyncMock()
        writer.drain = AsyncMock()
        writer.write.side_effect = lambda frame: reader.feed_data(
            calendar_response(frame[8:12])
        )
        self.writers.append(writer)
        return reader, writer

    async def receive(
        self, seconds, offset=-3, *, wrong_day=False, copies=1, dst=False
    ):
        self.move(seconds)
        self.reader.feed_data(self.calendar(offset, wrong_day=wrong_day) * copies)
        if dst:
            async_fire_time_changed(self.hass, self.now)
        await asyncio.sleep(0)
        await self.hass.async_block_till_done()

    async def telemetry_until(self, seconds, frames):
        """Keep the link alive during a long gap between calendar samples."""
        for at in range(self.seconds, seconds, 20):
            self.move(at)
            self.reader.feed_data(frames["0xe1"])
            await self.hass.async_block_till_done()
            assert self.entry.runtime_data.connected
            assert self.entry.runtime_data.get("fan_level").value == 3

    async def reconnect(self, seconds=301):
        previous = self.writers[-1]
        runtime = self.entry.runtime_data
        self.reader.feed_eof()
        await self.hass.async_block_till_done()
        assert not runtime.connected
        previous.close.assert_called_once()
        self.move(seconds)
        await fire_time(self.hass, self.freezer, self.now)
        assert runtime.connected and runtime.writer is self.writers[-1]
        assert runtime.writer is not previous

    def assert_silent(self):
        for writer in self.writers:
            writer.write.assert_not_called()
        assert self.entry.runtime_data.clock_bytes_attempted == 0


@pytest.fixture
def enable_reconnect_entity():
    """Reconnect scenarios start with the user's explicit registry opt-in."""
    return True


@pytest.fixture
async def gateway(
    hass, freezer, tmp_path, monkeypatch, request, enable_reconnect_entity
):
    hass.config.config_dir = str(tmp_path)
    await hass.config.async_set_time_zone(ZONE.key)
    scenario = getattr(request, "param", False)
    dst = scenario is True
    start = START if dst else START + timedelta(days=1)
    peer = Gateway(hass, freezer, scenario if isinstance(scenario, datetime) else start)
    # Advance only the two consumers of receipt times. HA keeps its event loop.
    clock = SimpleNamespace(monotonic=lambda: peer.seconds)
    monkeypatch.setattr(coordinator, "time", clock)
    monkeypatch.setattr(p2_clock, "time", clock)
    monkeypatch.setattr("custom_components.proxon_hesp.hesp.transport.time", clock)
    monkeypatch.setattr(
        "custom_components.proxon_hesp.hesp.transport.select", lambda *_: ([], [], [])
    )
    monkeypatch.setattr(
        "custom_components.proxon_hesp.hesp.transport.open_stream", peer.connect
    )
    entry = peer.entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="synthetic-p2",
        title="Synthetic P2",
        options={
            CONF_EVENT_CAPTURE: True,
            CONF_AUTO_CLOCK_SYNC: dst,
            CONF_P2_REFERENCE_DISPLAY: True,
        },
        data={"host": "synthetic.invalid", "port": 4196, "profile": PROFILE},
    )
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    unique_id = f"{entry.unique_id}_{CONF_RECONNECT_CLOCK_SYNC}"
    if enable_reconnect_entity:
        registry.async_get_or_create(
            "switch", DOMAIN, unique_id, config_entry=entry, disabled_by=None
        )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    peer.switch = registry.async_get_entity_id("switch", DOMAIN, unique_id)
    try:
        assert peer.switch
        if enable_reconnect_entity:
            assert hass.states.is_state(peer.switch, "off")
        peer.assert_silent()
        yield peer
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize("enable_reconnect_entity", [False])
async def test_all_switches_cannot_opt_in_to_reconnect_by_default(hass, gateway):
    entry = gateway.entry
    switch = er.async_get(hass).async_get(gateway.switch)
    assert switch.disabled_by == er.RegistryEntryDisabler.INTEGRATION
    assert hass.states.get(gateway.switch) is None
    # One calendar sample allows no initial correction by the existing DST switch.
    await turn(hass, "all", "turn_on")
    assert entry.options[CONF_AUTO_CLOCK_SYNC] is True
    assert CONF_RECONNECT_CLOCK_SYNC not in entry.options
    await gateway.receive(1)
    await gateway.reconnect()
    await gateway.receive(301)
    await gateway.receive(305)
    gateway.assert_silent()

    # Enabling the entity only exposes the switch. It still needs turning on.
    er.async_get(hass).async_update_entity(gateway.switch, disabled_by=None)
    await hass.async_block_till_done()
    gateway.bootstrap = True
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.is_state(gateway.switch, "off")
    assert CONF_RECONNECT_CLOCK_SYNC not in entry.options
    gateway.assert_silent()


async def test_disabling_registry_entry_disarms_even_with_saved_opt_in(hass, gateway):
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1)
    await gateway.reconnect()
    await gateway.receive(301)
    er.async_get(hass).async_update_entity(
        gateway.switch, disabled_by=er.RegistryEntryDisabler.USER
    )
    await hass.async_block_till_done()
    assert hass.states.get(gateway.switch) is None
    assert gateway.entry.options[CONF_RECONNECT_CLOCK_SYNC] is True
    await gateway.receive(305)
    gateway.assert_silent()

    gateway.bootstrap = True
    assert await hass.config_entries.async_reload(gateway.entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(gateway.switch) is None
    assert gateway.entry.options[CONF_RECONNECT_CLOCK_SYNC] is True
    await gateway.receive(306)
    await gateway.reconnect(606)
    await gateway.receive(606)
    await gateway.receive(610)
    gateway.assert_silent()


@pytest.mark.parametrize("gateway", [True], indirect=True)
async def test_clock_options_visible_before_and_after_disabling_both(hass, gateway):
    entry = gateway.entry
    dst = er.async_get(hass).async_get_entity_id(
        "switch", DOMAIN, f"{entry.unique_id}_{CONF_AUTO_CLOCK_SYNC}"
    )
    report = await async_get_config_entry_diagnostics(hass, entry)
    assert report["clock"]["reference_selected"] is True
    assert CONF_RECONNECT_CLOCK_SYNC not in entry.options
    assert report["clock"]["saved_options"] == {
        "auto_clock_sync": True,
        "reconnect_clock_sync": False,
    }

    await turn(hass, gateway.switch, "turn_on")
    await turn(hass, dst, "turn_off")
    report = await async_get_config_entry_diagnostics(hass, entry)
    assert report["clock"]["saved_options"] == {
        "auto_clock_sync": False,
        "reconnect_clock_sync": True,
    }
    await turn(hass, gateway.switch, "turn_off")
    gateway.bootstrap = True
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    report = await async_get_config_entry_diagnostics(hass, entry)
    assert report["clock"]["saved_options"] == {
        "auto_clock_sync": False,
        "reconnect_clock_sync": False,
    }
    assert hass.states.is_state(dst, "off")
    assert hass.states.is_state(gateway.switch, "off")
    gateway.assert_silent()


@pytest.mark.parametrize(
    ("legacy", "expected"),
    [
        ({CONF_AUTO_CLOCK_SYNC: True}, (True, False)),
        ({CONF_AUTO_CLOCK_SYNC: True, CONF_RECONNECT_CLOCK_SYNC: True}, (True, True)),
        ({CONF_AUTO_CLOCK_SYNC: 1, CONF_RECONNECT_CLOCK_SYNC: "yes"}, (None, None)),
    ],
)
async def test_inactive_clock_preferences_survive_in_diagnostics_only(
    hass, gateway, legacy, expected
):
    entry = gateway.entry
    # 0.18.1 retained the clock options when clearing the P2 selection.
    original = {CONF_P2_REFERENCE_DISPLAY: False, **legacy}
    hass.config_entries.async_update_entry(entry, options=original)
    await hass.async_block_till_done()
    for key in (CONF_AUTO_CLOCK_SYNC, CONF_RECONNECT_CLOCK_SYNC):
        switch = er.async_get(hass).async_get_entity_id(
            "switch", DOMAIN, f"{entry.unique_id}_{key}"
        )
        assert hass.states.is_state(switch, "unavailable")
    report = await async_get_config_entry_diagnostics(hass, entry)
    assert report["clock"]["reference_selected"] is False
    assert report["clock"]["saved_options"] == {
        "auto_clock_sync": expected[0],
        "reconnect_clock_sync": expected[1],
    }
    assert entry.options == original

    # Saving the inactive profile clears dormant rights without enabling it.
    flow = hass.config_entries.options
    fid = (await flow.async_init(entry.entry_id))["flow_id"]
    result = await flow.async_configure(fid, {CONF_P2_REFERENCE_DISPLAY: False})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    report = await async_get_config_entry_diagnostics(hass, entry)
    assert report["clock"]["reference_selected"] is False
    assert report["clock"]["saved_options"] == {
        "auto_clock_sync": False,
        "reconnect_clock_sync": False,
    }
    assert CONF_AUTO_CLOCK_SYNC not in entry.options
    assert CONF_RECONNECT_CLOCK_SYNC not in entry.options
    gateway.assert_silent()


@pytest.mark.parametrize("gateway", [False, True], ids=["normal", "dst"], indirect=True)
async def test_only_one_set_after_outage_with_calendar_echo(hass, gateway, monkeypatch):
    entry = gateway.entry
    runtime = entry.runtime_data
    dst = entry.options[CONF_AUTO_CLOCK_SYNC]
    offset = -60 if dst else -3
    await turn(hass, gateway.switch, "turn_on")
    assert hass.states.is_state(gateway.switch, "on")
    assert entry.options[CONF_RECONNECT_CLOCK_SYNC] is True
    assert entry.runtime_data is runtime
    await gateway.receive(1)
    gateway.assert_silent()
    await gateway.reconnect()
    await gateway.receive(301, offset)
    gateway.assert_silent()
    assert runtime.clock.last_check["result"] == "waiting_for_calendar"

    sync = AsyncMock(wraps=runtime.sync_clock)
    monkeypatch.setattr(runtime, "sync_clock", sync)
    await gateway.receive(305, offset, dst=dst)
    if dst:
        assert {call.kwargs["source"] for call in sync.await_args_list} == {
            "dst",
            "reconnect",
        }
    target = calendar_frame(gateway.now.astimezone(ZONE))
    gateway.writers[0].write.assert_not_called()
    gateway.writers[1].write.assert_called_once_with(target)
    assert runtime.clock_sync_status == "confirmed"
    assert runtime.clock_bytes_attempted == runtime.clock_bytes_confirmed == len(target)
    assert runtime.application_bytes_sent == len(target)
    assert runtime.clock.journal.record.status == "confirmed"
    # Even renewed drift beyond the cooldown cannot reuse this outage.
    await gateway.receive(325, offset)
    await gateway.receive(345, offset)
    assert runtime.reconnects == 1
    gateway.writers[1].write.assert_called_once_with(target)


async def _reload_after_first_attempt(hass, gateway):
    gateway.move(310)
    gateway.bootstrap = True
    assert await hass.config_entries.async_reload(gateway.entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize("gateway", [True], indirect=True)
@pytest.mark.parametrize("reload_entry", [False, True])
@pytest.mark.parametrize("lost_echo", [False, True])
async def test_reconnect_before_dst_prevents_another_correction(
    hass, gateway, reload_entry, lost_echo
):
    # Recovery qualifies at 04:14:15, outside the 30 s cooldown by 04:15.
    gateway.start -= timedelta(seconds=45)
    gateway.move(0)
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1, -60)
    await gateway.reconnect()
    await gateway.receive(301, -60)
    writer = gateway.writers[-1]
    echo = writer.write.side_effect
    if lost_echo:
        writer.write.side_effect = None
        writer.drain.side_effect = OSError("Unconfirmed calendar")
    await gateway.receive(305, -60)
    if lost_echo:
        writer.write.side_effect = echo
        writer.drain.side_effect = None
    writer.write.assert_called_once()
    record = gateway.entry.runtime_data.clock.journal.record
    assert record.source == "reconnect" and record.unresolved == lost_echo
    if reload_entry:
        await _reload_after_first_attempt(hass, gateway)

    # The device still reports the one-hour lag. Even a passive resolution
    # is not permission for the scheduled callback to retry this correction.
    for second in (312, 317, 322, 340, 345, 350):
        await gateway.receive(second, -60)
    runtime = gateway.entry.runtime_data
    assert not runtime.clock.journal.blocked
    assert gateway.now == BERLIN_SPRING
    await fire_time(hass, gateway.freezer, gateway.now)
    assert runtime.clock.last_check["result"] == "already_attempted_today"
    assert runtime.clock.journal.record.operation_id == record.operation_id
    assert sum(w.write.call_count for w in gateway.writers) == 1

    # A deliberate manual correction remains possible after the cooldown.
    await runtime.sync_clock()
    assert runtime.clock.journal.record.source == "manual"
    assert runtime.clock.journal.record.status == "confirmed"
    assert runtime.clock.journal.automatic_attempted(gateway.now.astimezone(ZONE))
    assert sum(w.write.call_count for w in gateway.writers) == 2


@pytest.mark.parametrize("gateway", [True], indirect=True)
@pytest.mark.parametrize("reload_entry", [False, True])
async def test_dst_first_discards_late_recovery_but_allows_a_new_outage(
    hass, gateway, monkeypatch, reload_entry, frames
):
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1, -60)
    await gateway.reconnect()
    await gateway.receive(301, -60)
    clock = gateway.entry.runtime_data.clock
    # Force the timer to run before the recovery job for the same sample.
    with monkeypatch.context() as patch:
        deferred = MagicMock()
        patch.setattr(clock, "_schedule", deferred)
        await gateway.receive(305, -60)
        deferred.assert_called_once()
        assert deferred.call_args.args[0] == "reconnect"
        await fire_time(hass, gateway.freezer, gateway.now)
    assert clock.journal.record.source == "dst"
    assert clock.journal.record.status == "confirmed"
    if reload_entry:
        await _reload_after_first_attempt(hass, gateway)
    await gateway.telemetry_until(340, frames)
    await gateway.receive(340, -60)
    await gateway.receive(345, -60)
    clock._schedule(*deferred.call_args.args)
    await hass.async_block_till_done()
    assert sum(w.write.call_count for w in gateway.writers) == 1

    # A new five-minute loss of all supported readings is a separate event.
    await gateway.reconnect(645)
    await gateway.receive(645, -60)
    await gateway.receive(650, -60)
    assert gateway.entry.runtime_data.clock.journal.record.source == "reconnect"
    gateway.writers[-1].write.assert_called_once()
    assert sum(w.write.call_count for w in gateway.writers) == 2


@pytest.mark.parametrize(
    "case",
    [
        "disabled",
        "no_armed_receipt",
        "short_gap",
        "other_traffic",
        "restart",
        "unstable",
        "revoked",
    ],
)
async def test_reconnect_needs_an_armed_outage_and_one_stable_connection(
    hass, gateway, case, frames
):
    if case != "disabled":
        await turn(hass, gateway.switch, "turn_on")
    if case != "no_armed_receipt":
        await gateway.receive(1)
    if case == "other_traffic":
        # A calendar can go silent before the rest of the telemetry.
        gateway.move(21)
        gateway.reader.feed_data(frames["0xe1"])
        await hass.async_block_till_done()
        assert gateway.entry.runtime_data.get("fan_level").value == 3
    if case == "restart":
        original = gateway.entry.runtime_data
        gateway.move(301)
        gateway.bootstrap = True
        assert await hass.config_entries.async_reload(gateway.entry.entry_id)
        await hass.async_block_till_done()
        assert gateway.entry.runtime_data is not original
        assert hass.states.is_state(gateway.switch, "on")
    else:
        first = 300 if case == "short_gap" else 301
        await gateway.reconnect(first)
        await gateway.receive(first)
    if case == "unstable":
        await gateway.reconnect(305)
    elif case == "revoked":
        await turn(hass, gateway.switch, "turn_off")
    await gateway.receive(305)
    await gateway.receive(310)
    gateway.assert_silent()


@pytest.mark.parametrize(
    "case",
    ["recording", "event", "aligned", "boundary", "weekday", "jump", "batch", "early"],
)
async def test_two_unambiguous_separate_calendar_receipts_required(hass, gateway, case):
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1)
    await gateway.reconnect()
    runtime = gateway.entry.runtime_data
    offset = {"aligned": 0, "boundary": -1}.get(case, -3)
    await gateway.receive(301, offset, copies=2 if case == "batch" else 1)
    gateway.assert_silent()
    if case == "recording":
        runtime.capture.start()
    elif case == "event":
        runtime.event_capture.observe_rpm(0)
        runtime.event_capture.observe_rpm(1000)
        assert runtime.event_capture.status == "recording"
    if case != "batch":
        await gateway.receive(
            304 if case == "early" else 305,
            5 if case == "jump" else offset,
            wrong_day=case == "weekday",
        )
    if case == "weekday":
        assert not runtime.decoder.last_calendar_valid
        assert runtime.get("device_datetime") is None
    if case == "recording":
        assert runtime.capture.reason == "recording" and runtime.capture.size > 0
        runtime.capture.stop()
    if case in {"weekday", "recording"}:
        # A later clean pair cannot replay an already consumed reconnect.
        await gateway.receive(310)
        await gateway.receive(315)
    gateway.assert_silent()


@pytest.mark.parametrize(("minutes", "offset"), [(75, -61), (76, 61)])
async def test_reconnect_across_spring_gap_never_corrects_one_minute(
    hass, gateway, minutes, offset
):
    # 01:59 in winter time and 03:00 in summer time differ by one real minute.
    gateway.start = START - timedelta(minutes=minutes) + timedelta(seconds=20)
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1)
    await gateway.reconnect()
    await gateway.receive(301, offset)
    await gateway.receive(305, offset)
    gateway.assert_silent()
    clock = gateway.entry.runtime_data.clock
    assert clock.last_comparison["device_minus_ha_minutes"] == offset
    assert clock.last_check["result"] == "offset_transition"
    assert clock.journal.record is None


async def test_offset_transition_cannot_clear_a_pending_clock(hass, gateway, frames):
    # Lose a genuine simulator reply before the DST change, then see two
    # consistent wall-clock differences straddling the skipped hour.
    gateway.start = START - timedelta(minutes=78) + timedelta(seconds=20)
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1)
    await gateway.reconnect()
    await gateway.receive(301)
    writer = gateway.writers[-1]
    writer.write.side_effect = None
    writer.drain.side_effect = OSError("Unconfirmed calendar")
    await gateway.receive(305)
    journal = gateway.entry.runtime_data.clock.journal
    assert journal.blocked and journal.record.status == "unconfirmed"
    await gateway.telemetry_until(481, frames)
    await gateway.receive(481, -61)
    await gateway.receive(485, -61)
    assert journal.blocked and not journal.record.resolved
    await gateway.telemetry_until(541, frames)
    await gateway.receive(541, 0)
    await gateway.receive(545, 0)
    assert journal.record.resolved and journal.record.status == "unconfirmed"
    writer.write.assert_called_once()


async def test_lost_confirmation_survives_reload_without_retry(hass, gateway):
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1)
    await gateway.reconnect()
    await gateway.receive(301)
    writer = gateway.writers[-1]
    writer.write.side_effect = None
    writer.drain.side_effect = OSError("Unconfirmed calendar")
    await gateway.receive(305)
    writer.write.assert_called_once_with(calendar_frame(gateway.now.astimezone(ZONE)))
    journal = gateway.entry.runtime_data.clock.journal
    assert journal.blocked and journal.record.status == "unconfirmed"

    gateway.move(345)
    gateway.bootstrap = True
    assert await hass.config_entries.async_reload(gateway.entry.entry_id)
    await hass.async_block_till_done()
    runtime = gateway.entry.runtime_data
    assert runtime.clock.journal.blocked
    assert runtime.clock.journal.record == journal.record
    await gateway.receive(349)
    await gateway.receive(353)
    assert runtime.clock.journal.record.resolved
    assert runtime.clock_sync_status == "unconfirmed"
    assert runtime.clock_bytes_confirmed == runtime.application_bytes_sent == 0
    writer.write.assert_called_once()
    gateway.writers[-1].write.assert_not_called()


async def test_quick_receipts_keep_a_spaced_pair(hass, gateway):
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1)
    await gateway.reconnect()
    await gateway.receive(301)
    await gateway.receive(303)
    gateway.assert_silent()
    await gateway.receive(305)
    gateway.writers[-1].write.assert_called_once()


async def test_bad_calendar_in_same_batch_invalidates_reconnect(hass, gateway):
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1)
    await gateway.reconnect()
    await gateway.receive(301)
    gateway.move(305)
    gateway.reader.feed_data(gateway.calendar(wrong_day=True) + gateway.calendar())
    await hass.async_block_till_done()
    await gateway.receive(310)
    await gateway.receive(315)
    gateway.assert_silent()


async def test_next_outage_can_qualify_after_recording_prevented_first(hass, gateway):
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1)
    await gateway.reconnect()
    await gateway.receive(301)
    runtime = gateway.entry.runtime_data
    runtime.capture.start()
    await gateway.receive(305)
    runtime.capture.stop()
    gateway.assert_silent()
    await gateway.reconnect(605)
    await gateway.receive(605)
    await gateway.receive(609)
    gateway.writers[-1].write.assert_called_once()
    assert runtime.clock_sync_status == "confirmed"


@pytest.mark.parametrize("restore", [False, True])
async def test_revoked_during_reservation_never_writes(
    hass, gateway, monkeypatch, restore
):
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1)
    await gateway.reconnect()
    await gateway.receive(301)
    runtime = gateway.entry.runtime_data
    reserve = runtime.clock.journal.reserve

    async def revoke(*args):
        await reserve(*args)
        await turn(hass, gateway.switch, "turn_off")
        if restore:
            await turn(hass, gateway.switch, "turn_on")

    monkeypatch.setattr(runtime.clock.journal, "reserve", revoke)
    await gateway.receive(305)
    gateway.assert_silent()
    assert runtime.clock.journal.record.status == runtime.clock_sync_status == "aborted"


async def test_recovery_expires_while_saving_even_with_a_fresh_pair(
    hass, gateway, monkeypatch, frames
):
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1)
    await gateway.reconnect()
    runtime = gateway.entry.runtime_data
    await gateway.telemetry_until(386, frames)
    await gateway.receive(386)
    reserve = runtime.clock.journal.reserve

    async def slow_save(*args):
        await reserve(*args)
        gateway.move(392)  # Same minute, 91 seconds after reception returned.

    monkeypatch.setattr(runtime.clock.journal, "reserve", slow_save)
    await gateway.receive(390)
    gateway.assert_silent()
    assert runtime.clock.journal.record.status == "aborted"


async def test_overdue_calendar_cannot_complete_pair_after_silence(hass, gateway):
    await turn(hass, gateway.switch, "turn_on")
    await gateway.receive(1)
    await gateway.reconnect()
    await gateway.receive(301)
    # No intervening telemetry. At the receiver deadline a newly buffered
    # calendar must not keep this stale connection alive.
    await gateway.receive(331)
    gateway.assert_silent()
    assert not gateway.entry.runtime_data.connected
    assert gateway.entry.runtime_data.clock.journal.record is None
    gateway.writers[-1].close.assert_called_once()


async def test_blueprint_needs_fresh_pair_and_no_builtin_schedule(hass, gateway):
    clock = gateway.entry.runtime_data.clock
    await gateway.receive(1)
    assert not clock.blueprint_ready
    await gateway.receive(5)
    assert clock.blueprint_ready
    hass.config_entries.async_update_entry(
        gateway.entry, options={**gateway.entry.options, CONF_AUTO_CLOCK_SYNC: True}
    )
    assert not clock.blueprint_ready
    gateway.assert_silent()

"""Reload an unacknowledged switch command after removing its HA permission."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from unittest.mock import Mock, call

from homeassistant.helpers import issue_registry as ir

from custom_components.proxon_hesp import bde_session, coordinator
from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.hesp.transport import ReceiptReader
from tests.test_bde_command_feedback import status
from tests.test_bde_control_entities import GRANTS, command_state, edit, ids
from tests.test_bde_ha_boost_transitions import change as change
from tests.test_bde_ha_replay import cycle
from tests.test_bde_receiver_latency import prepare
from tests.test_bde_transaction import COMFORT, NEXT, TRIGGER


async def test_revoked_switch_reconciles_only_from_new_traffic(
    hass, monkeypatch, change
):
    """Use the switch and options flow so the journal and entity already exist."""
    at = await prepare(change)
    await change.receive(at, TRIGGER)
    change.expected.append(call(change.command))
    assert change.writer.write.call_args_list == change.expected
    await change.receive(at + 0.080, NEXT)  # No acknowledgement for the SET.
    await change.rejected("acknowledgement")
    original = change.session.journal.record
    entry = change.session.entry
    previous = status(hass)
    await edit(hass, entry, {GRANTS["boost"]: False})
    assert not change.session.permissions
    assert hass.states.is_state(change.entity, "unavailable")

    # Two cycles on the old connection cannot shorten the new observation.
    change.turn += 1
    await change.rotation(COMFORT)
    await change.rotation(COMFORT)
    await change.receive(100 + change.turn * 4.9, TRIGGER)
    assert change.session.blocked

    now = bde_session.time.monotonic()
    monkeypatch.setattr(bde_session.time, "monotonic", lambda: now)
    monkeypatch.setattr(bde_session, "wall_time", lambda: 1_700_000_000 + now)
    writer = Mock()
    writer.is_closing.return_value = False

    @asynccontextmanager
    async def receiver(host, port, writer_callback):
        nonlocal now
        reader = ReceiptReader()
        writer_callback(writer)
        # Reconnect mid-cycle. Its tail is not a complete observation.
        now += 4.85
        reader.feed_data(b"".join(cycle(COMFORT)[66:]))
        yield reader

    monkeypatch.setattr(coordinator, "open_receiver", receiver)

    async def reload_entry():
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert ids(hass)["boost"] == change.entity
        assert hass.states.is_state(change.entity, "unavailable")
        assert status(hass).entity_id == previous.entity_id
        assert not entry.runtime_data.bde_permissions
        return entry.runtime_data._bde_session

    session = await reload_entry()
    assert session is not change.session
    issues = ir.async_get(hass)

    def assert_waiting():
        assert session.blocked and session.journal.record == original
        assert issues.async_get_issue(DOMAIN, session._issue_id) is not None
        assert command_state(hass) == ("unconfirmed", "boost")
        assert status(hass).attributes["missing_confirmation"] == "acknowledgement"
        assert "resolution" not in status(hass).attributes

    async def receive(frames):
        nonlocal now
        for raw in frames:
            now += 0.05
            session.runtime._reader.feed_data(raw)
            await asyncio.sleep(0)
        await hass.async_block_till_done()

    # OFF agrees with a stop and contradicts a start. Only the next 02D9
    # closes the third complete rotation, regardless of the requested state.
    assert_waiting()
    await receive(cycle(COMFORT) * 3)
    assert_waiting()
    await receive([TRIGGER])
    resolved = replace(original, resolution="passive", observed=False)

    def assert_reconciled(current):
        assert not current.permissions
        assert hass.states.is_state(change.entity, "unavailable")
        assert not current.blocked and current.journal.record == resolved
        assert current.status == "unconfirmed"
        assert current.attempted == current.confirmed == current.sent_bytes == 0
        assert current.runtime.application_bytes_sent == 0
        assert issues.async_get_issue(DOMAIN, current._issue_id) is None
        assert command_state(hass) == ("reconciled", "boost")
        assert status(hass).attributes["resolution"] == "passive"
        assert status(hass).attributes["missing_confirmation"] == "acknowledgement"
        assert status(hass).context.id != previous.context.id

    assert_reconciled(session)
    assert_reconciled(await reload_entry())
    writer.write.assert_not_called()
    writer.writelines.assert_not_called()

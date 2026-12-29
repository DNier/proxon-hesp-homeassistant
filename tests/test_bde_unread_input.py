"""HA can start an action before asyncio delivers a readable socket to its reader."""

import socket
from select import select
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp.hesp import transport
from tests.test_bde_result import _check, _select_mode
from tests.test_bde_result import panel as panel
from tests.test_bde_transaction import ECO3, reply


@pytest.fixture
def wire(panel, monkeypatch):
    # No network or running transport. Keep the kernel and Reader states
    # separate until after the HA service has made its decision.
    endpoint, peer = socket.socketpair(socket.AF_UNIX)
    with endpoint, peer:
        endpoint.setblocking(False)
        panel.writer.get_extra_info.return_value = endpoint
        monkeypatch.setattr(transport, "select", select)
        yield endpoint, peer
        panel.writer.write.assert_not_called()


@pytest.mark.parametrize("phase", ["unchanged", "new", "follow_up"])
@pytest.mark.parametrize("fault", ["input", "eof", "closed"])
async def test_unread_socket_cannot_authorize_an_action(
    hass, panel, wire, monkeypatch, phase, fault
):
    endpoint, peer = wire
    ctx = Context()
    if phase == "follow_up":
        await _select_mode(hass, ctx)

    reserve = AsyncMock(side_effect=AssertionError("unexpected journal write"))
    monkeypatch.setattr(panel.session.journal, "reserve", reserve)
    counter = reply(0x191, 3)  # Comfort supersedes the earlier Eco Winter report.
    if fault == "input":
        peer.sendall(counter)
    elif fault == "eof":
        peer.shutdown(socket.SHUT_WR)
    else:
        endpoint.close()
    assert not panel.session.runtime.pending_input
    assert not panel.session.runtime.receiver_closed
    if fault != "closed":
        assert select([endpoint], [], [], 0)[0] == [endpoint]

    with pytest.raises(HomeAssistantError) as error:
        if phase == "follow_up":
            await _check(hass, ctx)
        elif phase == "new":
            await panel.select(2)
        else:
            await _select_mode(hass, ctx)
    if phase == "follow_up":
        assert error.value.translation_key == "bde_result_missing"
    else:
        assert error.value.translation_key == "bde_control_panel_conflict"
        assert panel.session.diagnostics()["panel_conflict"] == "pending_input"
    reserve.assert_not_called()

    if fault == "input":
        # The check must consume no bytes, even when rejecting a command.
        pending = endpoint.recv(64)
        assert pending == counter
        with pytest.raises(HomeAssistantError):
            await _check(hass, ctx)
        # Feed the unmodified counter-report to the normal decoder. A new
        # request still has to wait for the next regular mode report.
        await panel.receive(101, pending)
        with pytest.raises(HomeAssistantError):
            await _select_mode(hass, Context())
        assert panel.session.diagnostics()["panel_conflict"] == "operating_mode"
        await panel.receive(102, ECO3.telemetry()[2][1])
        retry = Context()
        await _select_mode(hass, retry)
        assert (await _check(hass, retry))["status"] == "unchanged"

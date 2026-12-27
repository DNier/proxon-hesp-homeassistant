"""Retired H201 action cannot reach even the strict transport backend."""

from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.proxon_hesp.t300_strict_port import (
    StrictPortConfig,
    StrictPortError,
    T300StrictPort,
)


def test_retired_reference_control_rejected_at_configuration():
    with pytest.raises(ValueError, match="invalid_reference_control"):
        StrictPortConfig(
            "synthetic.invalid",
            4196,
            20,
            reference_control="clock_minute_qualification",
        )


@pytest.mark.parametrize(
    "mode,reason",
    [
        (None, "calendar_write_not_allowed"),
        ("reader", "reference_read_only"),
        ("combined", "reference_combined_only"),
        ("legionella_config", "reference_d04_only"),
        ("target_temperature", "reference_menu_b_only"),
    ],
)
@pytest.mark.parametrize("callback", [True, False])
async def test_no_calendar_dispatch_even_with_an_old_valid_minute(
    mode, reason, callback
):
    config = StrictPortConfig(
        "synthetic.invalid",
        4196,
        20,
        reference_control=None if mode == "reader" else mode,
        allowed_settings=frozenset({"legionella_config"})
        if mode == "combined"
        else None,
    )
    port = T300StrictPort(config, reference_read_only=mode == "reader")
    port._execute = AsyncMock(side_effect=AssertionError("unexpected dispatch"))
    admission = Mock(side_effect=AssertionError("unexpected admission"))
    for address in range(200, 207):
        with pytest.raises(StrictPortError, match=reason):
            await port.write_register_once(
                address, 32, before_dispatch=admission if callback else None
            )
    port._execute.assert_not_awaited()
    admission.assert_not_called()
    if mode not in (None, "reader"):
        assert 201 not in port.runtime_proof["write_registers"]

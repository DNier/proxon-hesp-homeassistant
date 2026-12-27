"""Exercise partial calendar images without assuming how the T300 writes D06."""

from datetime import UTC, datetime, timedelta
from itertools import product

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.proxon_hesp import const as c
from custom_components.proxon_hesp import t300
from custom_components.proxon_hesp.t300_clock import ClockDisplayError, describe_clock
from custom_components.proxon_hesp.t300_write_plan import propose_clock
from tests.test_t300_clock_action import calendar_entry as calendar_entry
from tests.test_t300_clock_pair import BERLIN, READ

# Thursday to Friday across New Year. All six displayed fields change.
BEFORE = [23, 59, 4, 31, 12, 26, 1]
AFTER = [0, 1, 5, 1, 1, 27, 1]
TARGET = datetime(2027, 1, 1, 0, 1, 10, tzinfo=BERLIN)
FIELDS = ("hour", "minute", "iso_weekday", "day", "month", "year")


def test_only_the_complete_24h_calendar_matches_across_new_year(subtests):
    proposal = propose_clock(TARGET, timezone=BERLIN, before_format=1)
    assert proposal.readback_expectation == tuple(enumerate(AFTER, start=200))
    assert proposal.function_code is None
    assert 206 not in proposal.affected_addresses
    end = TARGET.astimezone(UTC)
    for mask in product((False, True), repeat=7):
        words = [AFTER[i] if changed else BEFORE[i] for i, changed in enumerate(mask)]
        if mask[-1]:
            words[-1] = 0  # Unexpected switch to 12-hour display.
        with subtests.test(words=words):

            def compare(words=words):
                return describe_clock(
                    words,
                    BERLIN,
                    end - timedelta(milliseconds=100),
                    end,
                    preview_minute=proposal.target_minute,
                )

            reported = datetime(2000 + words[5], words[4], words[3])
            if not words[-1]:
                with pytest.raises(ClockDisplayError, match="ambiguous_12h_clock"):
                    compare()
            elif reported.isoweekday() != words[2]:
                with pytest.raises(ClockDisplayError, match="invalid_clock_weekday"):
                    compare()
            else:
                result = compare()
                expected = {key for i, key in enumerate(FIELDS) if not mask[i]}
                assert result["words"] == words
                assert set(result["target_preview"]["differences"]) == expected
                assert set(result["display_comparison"]["differences"]) == expected
                same = result["display_comparison"]["status"] == "same_minute"
                assert same == (words == AFTER)


@pytest.mark.parametrize("strategy", [c.T300_READ_ESPHOME_REFERENCE])
async def test_display_match_does_not_confirm_a_command(
    hass, calendar_entry, monkeypatch
):
    entry, calls, _, clock, _ = calendar_entry
    runtime = entry.runtime_data
    monkeypatch.setattr(t300, "_utcnow", lambda: TARGET.astimezone(UTC))
    calls.clear()

    async def compare(reply):
        clock[:] = reply
        return await hass.services.async_call(
            c.DOMAIN,
            "read_t300_clock",
            {
                "config_entry_id": entry.entry_id,
                "preview_datetime": "2027-01-01 00:01:00",
            },
            blocking=True,
            return_response=True,
        )

    # Correct hour/minute alone do not prove the date. A later inconsistent
    # weekday cannot overwrite the last reliable comparison or initiate a retry.
    incomplete = await compare([*AFTER[:2], *BEFORE[2:]])
    assert incomplete["device_minus_ha_minutes"] == -1440
    assert set(incomplete["target_preview"]["differences"]) == set(FIELDS[2:])
    saved = dict(runtime.last_clock_comparison)
    with pytest.raises(HomeAssistantError) as error:
        await compare([0, 1, 4, 1, 1, 27, 1])
    assert error.value.translation_key == "t300_invalid_clock_weekday"
    assert runtime.last_clock_comparison == saved
    assert calls == [READ, READ]

    result = await compare(AFTER)
    assert result["display_comparison"]["status"] == "same_minute"
    assert result["target_preview"]["differences"] == {}
    assert result["comparison_pair"]["status"] == "first_observation"
    assert runtime.control_state["clock_words"] is None
    assert calls == [READ, READ, READ]

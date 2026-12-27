"""HA labels for diagnostic reads must describe the actual register groups."""

import pytest
from homeassistant.helpers import selector, service
from homeassistant.helpers.translation import async_get_translations
from homeassistant.setup import async_setup_component

from custom_components.proxon_hesp.const import DOMAIN
from custom_components.proxon_hesp.t300_acquisition import CANDIDATES
from custom_components.proxon_hesp.t300_services import START_SCHEMA


@pytest.mark.parametrize("language", ["de", "en"])
async def test_t300_recording_labels_match_ha_service_and_read_plan(hass, language):
    assert await async_setup_component(hass, DOMAIN, {})
    actions = (await service.async_get_all_descriptions(hass))[DOMAIN]
    field = actions["start_t300_acquisition"]["fields"]["candidates"]
    choice = selector.selector(field["selector"])
    select = field["selector"]["select"]
    keys = select["options"]
    assert keys == list(CANDIDATES)
    assert choice(keys) == keys
    request = {"config_entry_id": "test"}
    assert START_SCHEMA(request)["candidates"] == []
    assert START_SCHEMA({**request, "candidates": choice(keys)})["candidates"] == keys

    labels = await async_get_translations(hass, language, "selector", [DOMAIN])
    prefix = f"component.{DOMAIN}.selector.{select['translation_key']}.options."
    for key, (_, reads) in CANDIDATES.items():
        address, name = labels[prefix + key].split(" · ", 1)
        assert name and key not in name
        assert address[0] == {3: "H", 4: "I"}[reads[0][0]]
        shown = []
        for part in address[1:].split(", "):
            bounds = part.split("–")
            shown.extend(range(int(bounds[0]), int(bounds[-1]) + 1))
        assert shown == list(dict.fromkeys(register for _, register in reads))

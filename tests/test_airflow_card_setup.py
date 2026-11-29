"""Exercise delivery of the bundled card through Home Assistant."""

from homeassistant.components import frontend
from homeassistant.loader import async_get_integration
from homeassistant.setup import async_set_domains_to_be_loaded, async_setup_component

from custom_components.proxon_hesp.const import DOMAIN


async def test_setup_serves_the_card_and_registers_its_module(
    hass, hass_client_no_auth, tmp_path
):
    # Use Home Assistant's frontend setup without its prebuilt UI assets.
    config = {frontend.DOMAIN: {"development_repo": str(tmp_path)}}
    async_set_domains_to_be_loaded(hass, {DOMAIN, frontend.DOMAIN})

    assert await async_setup_component(hass, DOMAIN, config)
    assert await async_setup_component(hass, DOMAIN, config)

    card_url = "/proxon_hesp/proxon-airflow-card.js"
    integration = await async_get_integration(hass, DOMAIN)
    module_url = f"{card_url}?v={integration.version}"
    assert hass.data[frontend.DATA_EXTRA_MODULE_URL].urls == {module_url}

    card_path = integration.file_path / "frontend" / "proxon-airflow-card.js"
    client = await hass_client_no_auth()
    async with client.get(module_url) as response:
        assert response.status == 200
        assert response.content_type in {"text/javascript", "application/javascript"}
        assert await response.read() == await hass.async_add_executor_job(
            card_path.read_bytes
        )
    async with client.get("/proxon_hesp/manifest.json") as response:
        assert response.status == 404


async def test_setup_keeps_frontend_optional(hass):
    assert await async_setup_component(hass, DOMAIN, {})
    assert frontend.DOMAIN not in hass.config.components
    assert hass.http is None

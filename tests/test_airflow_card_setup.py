"""Exercise delivery of the bundled card through Home Assistant."""

from homeassistant.components import frontend
from homeassistant.loader import async_get_integration
from homeassistant.setup import async_set_domains_to_be_loaded, async_setup_component

from custom_components.proxon_hesp.const import DOMAIN


async def test_setup_serves_both_cards_and_registers_each_module_once(
    hass, hass_client_no_auth, tmp_path
):
    # Use Home Assistant's frontend setup without its prebuilt UI assets.
    config = {frontend.DOMAIN: {"development_repo": str(tmp_path)}}
    async_set_domains_to_be_loaded(hass, {DOMAIN, frontend.DOMAIN})

    assert await async_setup_component(hass, DOMAIN, config)
    assert await async_setup_component(hass, DOMAIN, config)

    integration = await async_get_integration(hass, DOMAIN)
    modules = {
        f"/proxon_hesp/{name}.js?v={integration.version}": integration.file_path
        / "frontend"
        / f"{name}.js"
        for name in ("proxon-airflow-card", "proxon-t300-card")
    }
    assert hass.data[frontend.DATA_EXTRA_MODULE_URL].urls == set(modules)
    client = await hass_client_no_auth()
    for module_url, card_path in modules.items():
        async with client.get(module_url) as response:
            assert response.status == 200
            assert response.content_type in {
                "text/javascript",
                "application/javascript",
            }
            assert await response.read() == await hass.async_add_executor_job(
                card_path.read_bytes
            )
    async with client.get("/proxon_hesp/manifest.json") as response:
        assert response.status == 404


async def test_setup_keeps_frontend_optional(hass):
    assert await async_setup_component(hass, DOMAIN, {})
    assert frontend.DOMAIN not in hass.config.components
    assert hass.http is None

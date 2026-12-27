"""Use Home Assistant's real test harness, with isolated fake gateways."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

# Import before HA switches to its temporary config directory. Individual
# offline tests need the same fixture as a run collecting the whole suite.
from custom_components.proxon_hesp import t300


@pytest.fixture
def hass_config_dir(tmp_path_factory):
    """Keep local operation histories independent across HA tests and runs."""
    return str(tmp_path_factory.mktemp("proxon-ha"))


@pytest.fixture(autouse=True)
def custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture(autouse=True)
def t300_mid_minute(monkeypatch):
    """Keep the T300 minute guard inert unless a test sets the wall clock."""
    monkeypatch.setattr(
        t300, "_utcnow", lambda: datetime(2026, 12, 10, 12, 0, 30, tzinfo=UTC)
    )


@pytest.fixture
def frames():
    fixture = Path(__file__).parent / "fixtures/panel_frames.json"
    return {
        key: bytes.fromhex(value)
        for key, value in json.loads(fixture.read_text()).items()
    }

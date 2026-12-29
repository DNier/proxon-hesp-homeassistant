"""Keep both quick starts aligned with the controls Home Assistant presents."""

import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "proxon_hesp"
GUIDES = {"de": "README.md", "en": "README.en.md"}


def test_upgrade_and_recovery_actions_in_both_guides():
    """Check user-facing actions and rollback fields against HA's action forms."""
    services = yaml.safe_load((COMPONENT / "services.yaml").read_text())
    guides = [(ROOT / name).read_text() for name in GUIDES.values()]
    german, english = [
        set(re.findall(r"`proxon_hesp\.([a-z0-9_]+)`", text)) for text in guides
    ]
    assert german == english
    assert german <= services.keys()
    assert {
        "get_p2_receive_timing",
        "read_t300_clock",
        "reconcile_t300_command",
        "stop_t300_acquisition",
        "read_t300_acquisition",
    } <= german
    fields = services["get_p2_receive_timing"]["fields"]
    for guide in guides:
        assert fields.keys() <= set(re.findall(r"`([a-z0-9_]+)`", guide))


@pytest.mark.parametrize("language", GUIDES)
def test_localized_permission_and_recovery_labels(language):
    """Readers must be able to identify grants and distinguish uncertain writes."""
    labels = json.loads((COMPONENT / "translations" / f"{language}.json").read_text())
    steps = labels["options"]["step"]
    sensors = labels["entity"]["sensor"]
    status = sensors["bde_command_status"]
    guide = " ".join((ROOT / GUIDES[language]).read_text().split())
    for name in (
        steps["init"]["data"]["p2_reference_display"],
        steps["init"]["data"]["configure_bde_controls"],
        steps["bde_controls"]["data"]["bde_control_mode"],
        steps["t300"]["data"]["t300_extra_readings"],
        steps["t300"]["data"]["t300_control_settings"],
        steps["t300"]["data"]["t300_select_all"],
        status["name"],
        status["state"]["aborted"],
        status["state"]["unconfirmed"],
        sensors["t300_clock_check_status"]["name"],
        sensors["fan_level_comparison"]["name"],
    ):
        assert name in guide

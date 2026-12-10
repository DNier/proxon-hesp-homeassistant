"""Fail-closed input checks for the external ESPHome host proof tool."""

from dataclasses import replace

import pytest
import yaml

from tools.check_t300_esphome_reference import (
    SOURCE_HASHES,
    Item,
    cpp_block,
    parse_witness,
    reference_items,
    timing_defaults,
    verify_sources,
)


def config(**changes):
    entry = {
        "platform": "modbus_controller",
        "modbus_controller_id": "proxon_t300",
        "register_type": "read",
        "address": 13,
        "id": "example_temperature",
        "value_type": "S_WORD",
        "register_count": 1,
    }
    entry.update(changes)
    return yaml.safe_dump({"sensor": [entry]}).encode()


def test_config_is_pinned_before_interpretation():
    with pytest.raises(ValueError, match="reference_config_pin_mismatch"):
        reference_items(config())


def test_public_input_shape_uses_word_register_defaults():
    found = reference_items(config(), verify_pin=False)
    assert found == [Item("sensor", "example_temperature", 4, 13, "S_WORD", 0xFFFFFFFF)]


@pytest.mark.parametrize(
    "changes",
    [
        {"force_new_range": True},
        {"assumed_state": True},
        {"skip_updates": 1},
        {"register_count": 2},
        {"offset": 2},
        {"byte_offset": 1},
        {"response_size": 4},
        {"value_type": "S_DWORD"},
        {"custom_command": [20, 4]},
    ],
)
def test_unknown_range_affecting_configuration_is_rejected(changes):
    with pytest.raises(ValueError, match="unsupported_reference_item_shape"):
        reference_items(config(**changes), verify_pin=False)


@pytest.mark.parametrize("address", [True, -1, 65536, "13"])
def test_address_is_an_exact_modbus_word_address(address):
    with pytest.raises(ValueError, match="invalid_reference_identity"):
        reference_items(config(address=address), verify_pin=False)


def test_unsafe_yaml_object_tags_cannot_execute():
    with pytest.raises(yaml.constructor.ConstructorError):
        reference_items(b"!!python/object/apply:os.system ['false']", verify_pin=False)


def test_secret_placeholder_does_not_read_an_external_secret():
    raw = config() + b"placeholder: !secret not_loaded_or_resolved\n"
    assert reference_items(raw, verify_pin=False)[0].address == 13


def test_mixed_entity_types_are_all_included_with_correct_functions():
    data = {
        group: [
            {
                "platform": "modbus_controller",
                "modbus_controller_id": "proxon_t300",
                "register_type": "read"
                if group in ("sensor", "binary_sensor")
                else "holding",
                "address": address,
                "id": group,
            }
        ]
        for address, group in enumerate(("sensor", "number", "binary_sensor", "switch"))
    }
    items = reference_items(yaml.safe_dump(data).encode(), verify_pin=False)
    assert [(item.group, item.function) for item in items] == [
        ("sensor", 4),
        ("number", 3),
        ("binary_sensor", 4),
        ("switch", 3),
    ]


def test_pinned_source_mismatch_fails_before_compilation(tmp_path):
    first = next(iter(SOURCE_HASHES))
    path = tmp_path / first
    path.parent.mkdir(parents=True)
    path.write_text("unreviewed source")
    with pytest.raises(ValueError, match="pinned_source_mismatch"):
        verify_sources(tmp_path)


def test_cpp_function_is_extracted_without_rewriting_its_body():
    function = "size_t Example::f() { if (true) { return 7; } return 0; }"
    assert (
        cpp_block("prefix\n" + function + "\nsuffix", "size_t Example::f()") == function
    )


@pytest.mark.parametrize("source", ["size_t f() {", "size_t f() {}\nsize_t f() {}"])
def test_cpp_extraction_rejects_missing_end_or_ambiguous_marker(source):
    with pytest.raises(ValueError, match="cpp_block_unbalanced|cpp_marker_not_unique"):
        cpp_block(source, "size_t f()")


def test_host_binding_matches_original_register_and_byte_offset():
    item = Item("sensor", "temperature", 4, 13, "S_WORD", 0xFFFFFFFF)
    requests, bindings = parse_witness("R 4 11 6\nI 0 4 11 4 2\n", [item])
    assert requests == [{"function": 4, "start": 11, "count": 6}]
    assert bindings[0]["byte_offset"] == 4


@pytest.mark.parametrize(
    "stdout",
    [
        "R 4 11 6\n",  # Missing entity binding.
        "R 4 11 6\nI 0 4 11 4 2\nI 0 4 11 4 2\n",  # Duplicated binding.
        "R 4 11 6\nI 1 4 11 4 2\n",  # Unknown entity.
        "R 4 11 6\nI 0 4 11 3 2\n",  # Odd byte offset.
        "R 4 11 6\nI 0 4 11 4 4\n",  # Incorrect word size.
        "R 4 11 6\nI 0 3 11 4 2\n",  # Wrong function.
        "R 4 11 2\nI 0 4 11 4 2\n",  # Range excludes the word.
        "R 4 20 1\nI 0 4 11 4 2\n",  # Binding points to another range.
        "invalid\n",  # Unexpected harness protocol.
    ],
)
def test_missing_or_incorrect_host_bindings_cannot_pass(stdout):
    item = Item("sensor", "temperature", 4, 13, "S_WORD", 0xFFFFFFFF)
    with pytest.raises(ValueError):
        parse_witness(stdout, [item])


def test_two_entities_at_the_same_word_are_both_required():
    item = Item("sensor", "temperature", 4, 13, "S_WORD", 0xFFFFFFFF)
    duplicate_word = replace(item, identity="second_interpretation")
    _, bindings = parse_witness(
        "R 4 13 1\nI 0 4 13 0 2\nI 1 4 13 0 2\n", [item, duplicate_word]
    )
    assert len(bindings) == 2


def test_timing_defaults_are_read_as_syntax_without_importing_external_code(tmp_path):
    modbus = tmp_path / "esphome/components/modbus/__init__.py"
    controller = tmp_path / "esphome/components/modbus_controller/__init__.py"
    modbus.parent.mkdir(parents=True)
    controller.parent.mkdir(parents=True)
    modbus.write_text(
        'dangerous_import()\ncv.Optional(CONF_SEND_WAIT_TIME, default="250ms")\n'
        'cv.Optional(CONF_TURNAROUND_TIME, default="100ms")\n'
    )
    controller.write_text('cv.Optional(CONF_COMMAND_THROTTLE, default="0ms")\n')
    assert timing_defaults(tmp_path) == {
        "send_wait_time": "250ms",
        "turnaround_time": "100ms",
        "command_throttle": "0ms",
    }
    modbus.write_text(modbus.read_text().replace('"250ms"', '"500ms"'))
    with pytest.raises(ValueError, match="schema_timing_defaults_changed"):
        timing_defaults(tmp_path)


def test_ambiguous_timing_defaults_fail_closed(tmp_path):
    modbus = tmp_path / "esphome/components/modbus/__init__.py"
    controller = tmp_path / "esphome/components/modbus_controller/__init__.py"
    modbus.parent.mkdir(parents=True)
    controller.parent.mkdir(parents=True)
    modbus.write_text('cv.Optional(CONF_SEND_WAIT_TIME, default="250ms")\n' * 2)
    controller.write_text("")
    with pytest.raises(ValueError, match="duplicate_schema_timing_default"):
        timing_defaults(tmp_path)

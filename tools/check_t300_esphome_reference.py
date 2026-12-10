"""Run pinned ESPHome range construction locally; never open a network/device.

ESPHome's GPLv3 C++ is read from an external source tree and used unchanged in a
short-lived host executable. No ESPHome implementation is bundled in this tool.
The host substitutes only platform/framework scaffolding and request collection.
"""

import argparse
import ast
import hashlib
import json
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass, replace
from pathlib import Path

import yaml

ESPHOME_VERSION = "2026.5.0"
ESPHOME_COMMIT = "15c546b80957bcef701c89eeab4742cac091c765"
REFERENCE_COMMIT = "074af63b6e975bf26c7a71a1c0127bb3b06e6e6d"
REFERENCE_BLOB = "cf8683bed0d0fae716f5bf466101a7963881da7b"
REFERENCE_REQUESTS = (
    (3, 0, 4),
    (3, 9, 2),
    (3, 25, 1),
    (4, 11, 6),
    (4, 23, 6),
    (4, 38, 1),
    (4, 59, 2),
)
BASE = "esphome/components/modbus_controller/"
MODBUS = "esphome/components/modbus/"
SOURCE_HASHES = {
    MODBUS + "__init__.py": (
        "7d320cd750eb97f707c8fb659f259d902a4e12efbf58cb1a9ae21d14fb2a1209"
    ),
    BASE + "modbus_controller.cpp": (
        "8a7ab923213bf033d85b1808122dddeb3b0fa800d8503cec440a960dd1f31e01"
    ),
    BASE + "modbus_controller.h": (
        "93f53d95b2052c16e0b27e4b90843ffbd5bebc406dac1c4d59dd04f4bbea6d22"
    ),
    BASE + "__init__.py": (
        "0aac96278c8203e48c558256c22c98cabf8e738e03b57c01839a7ed1052699dc"
    ),
    BASE + "sensor/__init__.py": (
        "6f9502bb316604ccc3a24c5c69921aefa04dec59f3c9aa99e865242ac65d3609"
    ),
    BASE + "sensor/modbus_sensor.h": (
        "af69bd7706d5c922f099cf54b2c9d68727df5a34605d068989dfb188f4417957"
    ),
    BASE + "binary_sensor/__init__.py": (
        "1864acc140b8bec2c5d5a48ac77d5da9cb37dd168aa1706cd83a6793b8151b46"
    ),
    BASE + "binary_sensor/modbus_binarysensor.h": (
        "a8dfda1837bcb09e03a6685be447de2ef75fca332c7c74edbafe10a075e096e2"
    ),
    BASE + "number/__init__.py": (
        "2220a02b109ee07703091f7360c117421e14b7cfc20cb6cca7088628b305631f"
    ),
    BASE + "number/modbus_number.h": (
        "b5ad9cdd45af79cd0d4a0231680c39a81ce24eeb5c4f8eebea51d55ebd1a387d"
    ),
    BASE + "switch/__init__.py": (
        "440ee9e615e4dd632ef4df60b260a8c41b3099d599e70ab0ffdb1fb184e5be15"
    ),
    BASE + "switch/modbus_switch.h": (
        "704384a4a17c0b2a780a2ca3f191e4a6cb3fb9c13626bad42ac990b2aab78a65"
    ),
    MODBUS + "modbus.h": (
        "c439ae7ccffb45fc713db6a24258aa86b922a09eb54b9ab663a62eb98ea91b97"
    ),
    MODBUS + "modbus_definitions.h": (
        "df21696ef753b23ec4aa934b5cc12c22094d967e2c462ca034d3179ade2a3b4c"
    ),
    MODBUS + "modbus_helpers.h": (
        "0f86f371d920df7380969f5ff807e6ed88695735ceccc3250f9a034af0a8d0e1"
    ),
}
CLASSES = {
    "sensor": ("ModbusSensor", "sensor/modbus_sensor.h"),
    "number": ("ModbusNumber", "number/modbus_number.h"),
    "binary_sensor": ("ModbusBinarySensor", "binary_sensor/modbus_binarysensor.h"),
    "switch": ("ModbusSwitch", "switch/modbus_switch.h"),
}


@dataclass(frozen=True)
class Item:
    group: str
    identity: str
    function: int
    address: int
    value_type: str
    bitmask: int


class ReferenceLoader(yaml.SafeLoader):
    """Accept only the reference's secret placeholders, without resolving them."""


ReferenceLoader.add_constructor(
    "!secret", lambda loader, node: loader.construct_scalar(node)
)


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def verify_sources(source: Path) -> dict[str, str]:
    verified = {}
    for name, wanted in SOURCE_HASHES.items():
        raw = (source / name).read_bytes()
        found = sha256(raw)
        if found != wanted:
            raise ValueError(f"pinned_source_mismatch: {name}")
        verified[name] = found
    return verified


def timing_defaults(source: Path) -> dict[str, str]:
    """Read reviewed schema defaults as syntax without importing ESPHome."""
    wanted = {
        "CONF_SEND_WAIT_TIME": "send_wait_time",
        "CONF_TURNAROUND_TIME": "turnaround_time",
        "CONF_COMMAND_THROTTLE": "command_throttle",
    }
    found = {}
    for path in (MODBUS + "__init__.py", BASE + "__init__.py"):
        for node in ast.walk(ast.parse((source / path).read_text())):
            if (
                not isinstance(node, ast.Call)
                or not isinstance(node.func, ast.Attribute)
                or node.func.attr != "Optional"
                or not node.args
                or not isinstance(node.args[0], ast.Name)
                or node.args[0].id not in wanted
            ):
                continue
            for keyword in node.keywords:
                if keyword.arg == "default" and isinstance(keyword.value, ast.Constant):
                    key = wanted[node.args[0].id]
                    if key in found:
                        raise ValueError("duplicate_schema_timing_default")
                    found[key] = keyword.value.value
    expected = {
        "send_wait_time": "250ms",
        "turnaround_time": "100ms",
        "command_throttle": "0ms",
    }
    if found != expected:
        raise ValueError("schema_timing_defaults_changed")
    return found


def reference_items(raw: bytes, *, verify_pin: bool = True) -> list[Item]:
    if verify_pin:
        blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        if blob != REFERENCE_BLOB:
            raise ValueError("reference_config_pin_mismatch")
    cfg = yaml.load(raw, Loader=ReferenceLoader)
    if not isinstance(cfg, dict):
        raise ValueError("invalid_reference_config")
    items = []
    for group in CLASSES:
        for entry in cfg.get(group, []):
            if entry.get("platform") != "modbus_controller":
                continue
            if entry.get("modbus_controller_id") != "proxon_t300":
                raise ValueError("unexpected_controller")
            register_type = entry.get("register_type")
            if register_type not in ("read", "holding"):
                raise ValueError("unexpected_register_type")
            if (
                entry.get("force_new_range", False) is not False
                or entry.get("assumed_state", False) is not False
                or entry.get("skip_updates", 0) != 0
                or entry.get("offset", 0) != 0
                or entry.get("byte_offset", 0) != 0
                or entry.get("response_size", 0) != 0
                or entry.get("register_count", 1) != 1
                or entry.get("value_type", "U_WORD") not in ("S_WORD", "U_WORD")
                or "custom_command" in entry
            ):
                raise ValueError("unsupported_reference_item_shape")
            address, bitmask = entry.get("address"), entry.get("bitmask", 0xFFFFFFFF)
            if (
                type(address) is not int
                or not 0 <= address <= 0xFFFF
                or type(bitmask) is not int
                or not 0 <= bitmask <= 0xFFFFFFFF
                or not isinstance(entry.get("id"), str)
            ):
                raise ValueError("invalid_reference_identity")
            items.append(
                Item(
                    group,
                    entry["id"],
                    4 if register_type == "read" else 3,
                    address,
                    entry.get("value_type", "U_WORD"),
                    bitmask,
                )
            )
    if len({item.identity for item in items}) != len(items):
        raise ValueError("duplicate_reference_identity")
    return items


def cpp_block(text: str, marker: str, *, declaration: bool = False) -> str:
    """Extract one hash-pinned declaration/function without changing its bytes."""
    if text.count(marker) != 1:
        raise ValueError("cpp_marker_not_unique")
    start = text.index(marker)
    opening = text.index("{", start)
    level, cursor = 1, opening + 1
    # These pinned fragments contain no braces inside literals/comments. Source
    # fingerprints above deliberately fail closed when any upstream byte changes.
    while level and cursor < len(text):
        level += (text[cursor] == "{") - (text[cursor] == "}")
        cursor += 1
    if level:
        raise ValueError("cpp_block_unbalanced")
    return text[start:cursor] + (";" if declaration else "")


def host_source(
    source: Path, items: list[Item], *, force_new_ranges: bool = False
) -> tuple[str, dict[str, str]]:
    """Wrap original C++ in local scaffolding; no algorithm is reimplemented."""
    fragments = {}

    def take(name, marker, *, declaration=False):
        fragment = cpp_block(
            (source / name).read_text(), marker, declaration=declaration
        )
        fragments[marker] = sha256(fragment.encode())
        return fragment

    header, impl = BASE + "modbus_controller.h", BASE + "modbus_controller.cpp"
    parts = [
        "#include <algorithm>\n#include <cstdint>\n#include <vector>\n#include <set>\n"
        "#include <iostream>\n#include <memory>\n"
        "#define ESP_LOGV(...) (void)0\n#define ESP_LOGVV(...) (void)0\n"
        "#define ESP_LOGW(...) (void)0\nnamespace esphome::modbus {",
        take(
            MODBUS + "modbus_definitions.h",
            "enum class ModbusRegisterType",
            declaration=True,
        ),
        take(
            MODBUS + "modbus_definitions.h",
            "enum class ModbusFunctionCode",
            declaration=True,
        ),
        take(MODBUS + "modbus.h", "enum ModbusRole", declaration=True),
        "}\nnamespace esphome::modbus::helpers {",
        take(
            MODBUS + "modbus_helpers.h", "enum class SensorValueType", declaration=True
        ),
        take(
            MODBUS + "modbus_helpers.h",
            "inline ModbusFunctionCode modbus_register_read_function",
        ),
        "}\nnamespace esphome::modbus_controller {\n"
        "using modbus::ModbusRegisterType; using modbus::helpers::SensorValueType;",
        take(header, "class SensorItem {", declaration=True),
        take(header, "class SensorItemsComparator {", declaration=True),
        "using SensorSet = std::set<SensorItem *, SensorItemsComparator>;",
        take(header, "struct RegisterRange {", declaration=True),
    ]
    for cls, path in CLASSES.values():
        parts += [
            "class " + cls + " : public SensorItem { public:",
            take(BASE + path, cls + "(ModbusRegisterType"),
            "void parse_and_publish(const std::vector<uint8_t>&) override {} };",
        ]
    parts += [
        "struct Parent { modbus::ModbusRole role{modbus::CLIENT}; };\n"
        "class ModbusController { public: Parent parent; Parent *parent_{&parent};\n"
        "SensorSet sensorset_; std::vector<RegisterRange> register_ranges_;\n"
        "std::vector<int> command_queue_; std::vector<RegisterRange> requests;\n"
        "size_t create_register_ranges_(); void update();\n"
        "void update_range_(RegisterRange&r) {requests.push_back(r);} };",
        take(impl, "size_t ModbusController::create_register_ranges_()"),
        take(impl, "void ModbusController::update()"),
        "}\nint main() { using namespace esphome::modbus_controller;\n"
        "ModbusController c; std::vector<std::shared_ptr<SensorItem>> owners;",
    ]
    for index, item in enumerate(items):
        cls = CLASSES[item.group][0]
        register_type = "READ" if item.function == 4 else "HOLDING"
        args = [
            "ModbusRegisterType::" + register_type,
            str(item.address),
            "0",
            str(item.bitmask) + "u",
        ]
        if item.group in ("sensor", "number"):
            args += ["SensorValueType::" + item.value_type, "1"]
        args += ["0", "true" if force_new_ranges else "false"]
        parts += [
            "owners.emplace_back(new " + cls + "(" + ",".join(args) + "));",
            f"c.sensorset_.insert(owners[{index}].get());",
        ]
    parts += [
        "c.create_register_ranges_(); c.update();\n"
        'for (auto&r:c.requests) {std::cout << "R " << static_cast<int>('
        "esphome::modbus::helpers::modbus_register_read_function(r.register_type))"
        ' << " " << r.start_address << " " << static_cast<int>(r.register_count)'
        ' << "\\n";}\n'
        "for(size_t i=0;i<owners.size();i++){auto&s=*owners[i];"
        ' std::cout << "I " << i << " " << static_cast<int>(s.register_type)'
        ' << " " << s.start_address << " " << static_cast<int>(s.offset)'
        ' << " " << s.get_register_size() << "\\n";} }',
    ]
    return "\n".join(parts), fragments


def parse_witness(stdout: str, items: list[Item]) -> tuple[list[dict], list[dict]]:
    requests, bindings, seen = [], [], set()
    for line in stdout.splitlines():
        tokens = line.split()
        if not tokens:
            raise ValueError("unexpected_host_output")
        if tokens[0] == "R" and len(tokens) == 4:
            function, start, count = map(int, tokens[1:])
            requests.append({"function": function, "start": start, "count": count})
        elif tokens[0] == "I" and len(tokens) == 6:
            index, function, start, offset, size = map(int, tokens[1:])
            if index in seen or not 0 <= index < len(items):
                raise ValueError("duplicate_or_invalid_host_binding")
            seen.add(index)
            item = items[index]
            if (
                function != item.function
                or size != 2
                or offset < 0
                or offset % 2
                or start + offset // 2 != item.address
            ):
                raise ValueError("incorrect_host_binding")
            bindings.append(
                {
                    **asdict(item),
                    "range_start": start,
                    "byte_offset": offset,
                    "response_bytes": size,
                }
            )
        else:
            raise ValueError("unexpected_host_output")
    if len(seen) != len(items):
        raise ValueError("missing_host_binding")
    for binding in bindings:
        if not any(
            r["function"] == binding["function"]
            and r["start"] == binding["range_start"]
            and binding["byte_offset"] + 2 <= 2 * r["count"]
            for r in requests
        ):
            raise ValueError("host_binding_outside_read_range")
    return requests, bindings


def execute_host(
    source: Path, items: list[Item], compiler: str, *, force_new_ranges: bool = False
) -> dict:
    generated, fragments = host_source(source, items, force_new_ranges=force_new_ranges)
    executable = shutil.which(compiler)
    if executable is None:
        raise ValueError("cpp_compiler_missing")
    with tempfile.TemporaryDirectory(prefix="t300-esphome-host-") as temporary:
        folder = Path(temporary)
        unit, binary = folder / "proof.cpp", folder / "proof"
        unit.write_text(generated)
        built = subprocess.run(
            [
                executable,
                "-std=c++17",
                "-Wall",
                "-Wextra",
                str(unit),
                "-o",
                str(binary),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=True,
        )
        run = subprocess.run(
            [str(binary)], capture_output=True, text=True, timeout=10, check=True
        )
    requests, bindings = parse_witness(run.stdout, items)
    return {
        "extracted_fragment_sha256": fragments,
        "generated_host_sha256": sha256(generated.encode()),
        "compiler": executable,
        "compiler_version": subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout.splitlines()[0],
        "compiler_stderr": built.stderr,
        "host_stderr": run.stderr,
        "host_stdout": run.stdout,
        "requests": requests,
        "input_item_count": len(items),
        "returned_word_count": sum(r["count"] for r in requests),
        "verified_bindings": bindings,
    }


def check(source: Path, config: Path, compiler: str) -> dict:
    fingerprints = verify_sources(source)
    raw = config.read_bytes()
    items = reference_items(raw)
    if len(items) != 22:
        raise ValueError("unexpected_reference_item_count")
    result = execute_host(source, items, compiler)
    found = tuple((r["function"], r["start"], r["count"]) for r in result["requests"])
    if found != REFERENCE_REQUESTS:
        raise ValueError("reference_request_plan_mismatch")
    forced = execute_host(source, items, compiler, force_new_ranges=True)
    if len(forced["requests"]) != 22 or any(
        r["count"] != 1 for r in forced["requests"]
    ):
        raise ValueError("force_new_range_control_failed")
    duplicate_items = [items[0], replace(items[0], identity="duplicate_word_control")]
    duplicate = execute_host(source, duplicate_items, compiler)
    if (
        duplicate["requests"]
        != [{"function": items[0].function, "start": items[0].address, "count": 1}]
        or len(duplicate["verified_bindings"]) != 2
    ):
        raise ValueError("same_word_reuse_control_failed")
    return {
        **result,
        "esphome_version": ESPHOME_VERSION,
        "esphome_commit": ESPHOME_COMMIT,
        "reference_commit": REFERENCE_COMMIT,
        "reference_blob": REFERENCE_BLOB,
        "reference_sha256": sha256(raw),
        "source_sha256": fingerprints,
        "pinned_schema_timing_defaults": timing_defaults(source),
        "control_runs": {
            "all_force_new_range": forced,
            "same_word_reuse": duplicate,
        },
        "scope": (
            "Original pinned C++ constructors, comparator, range-builder, value-size "
            "calculation and update iteration, executed in a minimal host scaffold."
        ),
        "limits": [
            "Host scaffold collects ranges instead of issuing UART requests.",
            "Not a complete ESPHome firmware build or an author-device wire trace.",
            "The author's exact ESPHome build is not pinned in the repository.",
            "Does not establish T300 block-read support or physical timing.",
        ],
        "network_requests": 0,
        "device_access": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--esphome-source", type=Path, required=True)
    parser.add_argument("--reference-config", type=Path, required=True)
    parser.add_argument("--compiler", default="clang++")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = check(args.esphome_source, args.reference_config, args.compiler)
    with args.output.open("x") as output:
        json.dump(result, output, indent=2)
        output.write("\n")
    print(
        json.dumps(
            {
                key: result[key]
                for key in (
                    "requests",
                    "input_item_count",
                    "returned_word_count",
                    "network_requests",
                    "device_access",
                )
            }
        )
    )


if __name__ == "__main__":
    main()

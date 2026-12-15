"""One fixed set of single-word controls for the T300 0038 reference blocks."""

from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType
from typing import Literal

from .t300_reference import REFERENCE_RANGES


@dataclass(frozen=True, slots=True)
class Setting:
    """The write grid is in raw register units, independent of display units."""

    address: int
    data_key: str
    menu: str
    kind: Literal["flag", "temperature", "minutes"]
    minimum: int
    maximum: int
    step: int
    source_id: str

    @property
    def scale(self) -> int:
        return 10 if self.kind == "temperature" else 1

    @property
    def block(self) -> tuple[int, int]:
        """Use the same holding-register request shape as normal polling."""
        return next(
            (start, count)
            for function, start, count in REFERENCE_RANGES
            if function == 3 and start <= self.address < start + count
        )

    def valid_read(self, raw: int) -> bool:
        if type(raw) is not int:
            return False
        if self.kind == "temperature":
            return 50 <= raw <= 800
        return self.minimum <= raw <= self.maximum

    def valid_write(self, raw: int) -> bool:
        return (
            self.valid_read(raw)
            and self.minimum <= raw <= self.maximum
            and (raw - self.minimum) % self.step == 0
        )

    def decode(self, raw: int) -> bool | float | int:
        if not self.valid_read(raw):
            raise ValueError("invalid_setting_readback")
        if self.kind == "flag":
            return bool(raw)
        return raw / self.scale if self.scale > 1 else raw

    def encode(self, value: bool | int | float | Decimal) -> int:
        """Reject rounding, clamping, truthy numbers and non-finite targets."""
        if self.kind == "flag":
            if type(value) is not bool:
                raise ValueError("invalid_setting_flag")
            return int(value)
        if type(value) not in (int, float, Decimal):
            raise ValueError("invalid_setting_number")
        proposed = Decimal(str(value))
        if not proposed.is_finite() or not 0 <= proposed <= self.maximum:
            raise ValueError("invalid_setting_number")
        raw = round(float(proposed) * self.scale)
        if not self.valid_write(raw) or Decimal(str(self.decode(raw))) != proposed:
            raise ValueError("invalid_setting_grid")
        return raw


# D01 uses the overlap of the upstream 10–80 °C grid with the documented
# 20–70 °C heater range on the separate gateway. This is a provisional UI
# limit, not a claim that H2003 is a direct register. D03 shows minutes on
# this controller. Its raw limits, unlike its unit, still need panel checks.
SETTINGS = MappingProxyType(
    {
        "target_temperature": Setting(
            0,
            "target_temperature",
            "B",
            "temperature",
            200,
            550,
            1,
            "T300:0038:menu-B:v1",
        ),
        "boost_configured": Setting(
            1, "boost_configured", "C", "flag", 0, 1, 1, "steuerlexi@074af63:H1"
        ),
        "operation_enabled": Setting(
            2, "operation_enabled", "A", "flag", 0, 1, 1, "steuerlexi@074af63:H2"
        ),
        "heat_rod_target": Setting(
            3,
            "heat_rod_target",
            "D01",
            "temperature",
            200,
            700,
            10,
            "T300:0038:D01:provisional-v1",
        ),
        "display_standby": Setting(
            9,
            "display_standby",
            "D03",
            "minutes",
            1,
            300,
            1,
            "T300:0038:D03:provisional-v1",
        ),
        "pv_priority_configured": Setting(
            10,
            "pv_priority_configured",
            "D05",
            "flag",
            0,
            1,
            1,
            "steuerlexi@074af63:H10",
        ),
        "legionella_config": Setting(
            25,
            "legionella_configured",
            "D04",
            "flag",
            0,
            1,
            1,
            "zathras777/t300@d24b5c1aa241a7b3d5f0acadceb9023ab4309aa8:D04",
        ),
    }
)

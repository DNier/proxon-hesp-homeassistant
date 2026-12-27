"""Preserve device setting increments in Home Assistant number services."""

from collections.abc import Callable
from fractions import Fraction
from math import isfinite

from homeassistant.components.number import NumberDeviceClass, NumberEntity
from homeassistant.const import UnitOfTemperature, UnitOfTime
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity import FLOAT_PRECISION

from .const import DOMAIN

# HA normally rounds to native precision, rounds bounds outwards and leaves
# the step unscaled. These are the non-native display units HA offers for
# our controls. Keep the ratio exact until returning a number to HA.
_CONVERSIONS = {
    UnitOfTemperature.CELSIUS: {
        UnitOfTemperature.FAHRENHEIT: (Fraction(9, 5), 32),
        UnitOfTemperature.KELVIN: (1, Fraction("273.15")),
    },
    UnitOfTime.MINUTES: {
        UnitOfTime.MICROSECONDS: (60_000_000, 0),
        UnitOfTime.MILLISECONDS: (60_000, 0),
        UnitOfTime.SECONDS: (60, 0),
        UnitOfTime.HOURS: (Fraction(1, 60), 0),
        UnitOfTime.DAYS: (Fraction(1, 1440), 0),
    },
}


def _as_state(value: float) -> float:
    """HA serializes floating point states with fewer significant digits."""
    return float(f"{value:.{FLOAT_PRECISION}}")


class DeviceNumber(NumberEntity):
    """Expose exactly the settings the device accepts, including unit overrides."""

    _invalid_number_key: str

    def _conversion(self) -> tuple[Fraction | int, Fraction | int] | None:
        return _CONVERSIONS.get(self.native_unit_of_measurement, {}).get(
            self.unit_of_measurement
        )

    def _convert_to_state_value(
        self,
        value: float,
        method: Callable[[float, int], float],
        device_class: NumberDeviceClass | None,
    ) -> float:
        if conversion := self._conversion():
            scale, offset = conversion
            result = float(Fraction(str(value)) * scale + offset)
            # A scene may replay the serialized endpoint, e.g. 1/1440 day.
            if value == self.native_min_value:
                return min(result, _as_state(result))
            if value == self.native_max_value:
                return max(result, _as_state(result))
            return result
        return super()._convert_to_state_value(value, method, device_class)

    def _calculate_step(self, min_value: float, max_value: float) -> float:
        if (conversion := self._conversion()) and self.native_step is not None:
            return float(Fraction(str(self.native_step)) * conversion[0])
        return super()._calculate_step(min_value, max_value)

    def convert_to_native_value(self, value: float) -> float:
        """Reject off-grid input before HA clamps it to a valid boundary."""
        if not (conversion := self._conversion()):
            return super().convert_to_native_value(value)
        scale, offset = conversion
        if isfinite(value) and self.native_step is not None:
            minimum = Fraction(str(self.native_min_value))
            step = Fraction(str(self.native_step))
            native = (Fraction(str(value)) - offset) / scale
            # One minute in hours has no finite decimal representation.
            # Accept only a real tick or its HA state representation.
            tick = minimum + round((native - minimum) / step) * step
            if minimum <= tick <= Fraction(str(self.native_max_value)):
                expected = float(tick * scale + offset)
                if value in (expected, _as_state(expected)):
                    return float(tick)
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key=self._invalid_number_key
        )

"""
Parameter system: Type-safe, unit-aware parameters.

Combines the best of:
- Qiskit-Metal: String units (user-friendly)
- KQCircuits: Type safety (robust)
"""

from copy import deepcopy
from enum import Enum
from typing import Any

import pint

from edaq.utils.logger import get_logger

logger = get_logger(__name__)

# Unit registry
ureg = pint.UnitRegistry()


class ParamType(Enum):
    """Parameter types."""

    Length = "length"
    Angle = "angle"
    Frequency = "frequency"
    Time = "time"
    Boolean = "boolean"
    Integer = "integer"
    Float = "float"
    String = "string"
    Dict = "dict"
    List = "list"


class Param:
    """
    Parameter descriptor with type validation and unit conversion.

    Attributes:
        param_type: Parameter type
        description: Human-readable description
        default: Default value
        unit: Default unit (for dimensional parameters)
        choices: Valid choices (for constrained parameters)
        bounds: (min, max) bounds (for numeric parameters)

    Example:
        >>> class Transmon(Component):
        ...     width = Param('Length', 'Pad width', default='400um')
        ...     height = Param('Length', 'Pad height', default='200um')
        ...     n_pads = Param('Integer', 'Number of pads', default=6, bounds=(2, 8))
    """

    def __init__(
        self,
        param_type: str | ParamType,
        description: str,
        default: Any = None,
        unit: str | None = None,
        choices: list[Any] | None = None,
        bounds: tuple[float, float] | None = None,
    ):
        """
        Initialize parameter.

        Args:
            param_type: Parameter type (ParamType enum or string)
            description: Description for documentation
            default: Default value
            unit: Unit string (e.g., 'um', 'deg', 'GHz')
            choices: List of valid choices
            bounds: (min, max) for numeric types
        """
        if isinstance(param_type, str):
            param_type = ParamType[param_type]

        self.param_type = param_type
        self.description = description
        self.default = default
        self.unit = unit
        self.choices = choices
        self.bounds = bounds
        # Name of the attribute this Param is bound to (set by __set_name__)
        self.name: str | None = None

    def __set_name__(self, owner: type, name: str) -> None:
        """
        Called automatically when the Param is assigned to a class attribute.

        Records the attribute name so descriptor access can look up the
        parsed value in the owning instance's ``options`` dict.
        """
        self.name = name

    def __get__(self, instance: Any, owner: type | None = None) -> Any:
        """
        Descriptor protocol: return the parsed value for an instance.

        When accessed on the class (``instance is None``) the Param itself is
        returned, so class-level introspection still works.

        Args:
            instance: Component instance, or None when accessed on the class
            owner: Owning class

        Returns:
            Parsed parameter value when accessed on an instance,
            otherwise the Param object itself.
        """
        if instance is None:
            return self

        options = instance.__dict__.get("options")
        if options is not None and self.name in options:
            return options[self.name]

        # Fall back to the parsed default if the instance has no options yet
        return self.parse(self.default)

    def __set__(self, instance: Any, value: Any) -> None:
        """
        Descriptor protocol: assign a parsed value into the instance options.

        Args:
            instance: Component instance
            value: New raw value (string with units, number, etc.)
        """
        options = instance.__dict__.get("options")
        if options is None:
            raise AttributeError(
                f"Cannot set parameter '{self.name}' before options are initialized"
            )
        options[self.name] = self.parse(value)

    def parse(self, value: Any) -> Any:
        """
        Parse and validate parameter value.

        Args:
            value: Input value (can be string with units)

        Returns:
            Parsed value in SI units (for dimensional types)

        Raises:
            ValueError: If validation fails
        """
        if value is None:
            value = deepcopy(self.default)
            if value is None:
                return None

        # Handle dimensional types
        if self.param_type == ParamType.Length:
            return self._parse_length(value)

        elif self.param_type == ParamType.Angle:
            return self._parse_angle(value)

        elif self.param_type == ParamType.Frequency:
            return self._parse_frequency(value)

        elif self.param_type == ParamType.Time:
            return self._parse_time(value)

        # Handle non-dimensional types
        elif self.param_type == ParamType.Boolean:
            if isinstance(value, str):
                normalized = value.strip().lower()
                if normalized in {"true", "1", "yes", "on"}:
                    return True
                if normalized in {"false", "0", "no", "off"}:
                    return False
                raise ValueError(f"Expected a boolean value, got {value!r}")
            if value not in (True, False, 0, 1):
                raise ValueError(f"Expected a boolean value, got {value!r}")
            return bool(value)

        elif self.param_type == ParamType.Integer:
            val = int(value)
            if self.bounds:
                self._check_bounds(val, self.bounds)
            return val

        elif self.param_type == ParamType.Float:
            float_val = float(value)
            if self.bounds:
                self._check_bounds(float_val, self.bounds)
            return float_val

        elif self.param_type == ParamType.String:
            if self.choices and value not in self.choices:
                raise ValueError(f"Value must be one of {self.choices}, got '{value}'")
            return str(value)

        elif self.param_type == ParamType.Dict:
            if not isinstance(value, dict):
                raise ValueError(f"Expected dict, got {type(value)}")
            return deepcopy(value)

        elif self.param_type == ParamType.List:
            if not isinstance(value, list):
                raise ValueError(f"Expected list, got {type(value)}")
            return deepcopy(value)

        else:
            return value

    def _parse_length(self, value: str | float) -> float:
        """Parse length parameter to meters."""
        if isinstance(value, str):
            quantity = ureg.parse_expression(value)
            return float(quantity.to("m").magnitude)
        else:
            return float(value)

    def _parse_angle(self, value: str | float) -> float:
        """Parse angle parameter to degrees (not radians for easier visualization)."""
        if isinstance(value, str):
            quantity = ureg.parse_expression(value)
            return float(quantity.to("deg").magnitude)
        else:
            return float(value)

    def _parse_frequency(self, value: str | float) -> float:
        """Parse frequency parameter to Hz."""
        if isinstance(value, str):
            quantity = ureg.parse_expression(value)
            return float(quantity.to("Hz").magnitude)
        else:
            return float(value)

    def _parse_time(self, value: str | float) -> float:
        """Parse time parameter to seconds."""
        if isinstance(value, str):
            quantity = ureg.parse_expression(value)
            return float(quantity.to("s").magnitude)
        else:
            return float(value)

    def _check_bounds(self, value: float, bounds: tuple[float, float]) -> None:
        """Check if value is within bounds."""
        min_val, max_val = bounds
        if value < min_val or value > max_val:
            raise ValueError(f"Value {value} out of bounds [{min_val}, {max_val}]")


def parse_options(component_class: type, options: dict[str, Any]) -> dict[str, Any]:
    """
    Parse component options using class parameter definitions.

    Args:
        component_class: Component class
        options: User-provided options

    Returns:
        Parsed options dictionary

    Raises:
        ValueError: If validation fails
    """
    parsed = {}

    # Get all Param attributes from class hierarchy
    for cls in component_class.__mro__:
        if cls is object:
            break

        for attr_name in dir(cls):
            if attr_name.startswith("_"):
                continue

            try:
                attr = getattr(cls, attr_name)
            except AttributeError:
                continue

            if isinstance(attr, Param):
                if attr_name in parsed:
                    continue
                # Use provided value or default
                if attr_name in options:
                    value = attr.parse(options[attr_name])
                else:
                    value = attr.parse(attr.default)

                parsed[attr_name] = value

    unknown = set(options) - parsed.keys()
    if unknown:
        raise ValueError(
            f"{component_class.__name__}: unknown options {sorted(unknown)}. "
            f"Available parameters: {', '.join(sorted(parsed))}"
        )

    return parsed


def parse_value(value: str | float, unit: str = "m") -> float:
    """
    Parse value with unit to float in specified unit.

    Example:
        >>> parse_value('30um', 'm')
        3e-05
        >>> parse_value('45deg', 'deg')
        45.0
    """
    if isinstance(value, str):
        quantity = ureg.parse_expression(value)
        return float(quantity.to(unit).magnitude)
    else:
        return float(value)


def format_value(value: float, unit: str) -> str:
    """
    Format a value expressed in SI base units into a display string.

    ``value`` is assumed to already be in base SI units (metre for lengths,
    hertz for frequencies, second for times). It is converted into ``unit``
    and printed in plain decimal notation, with no automatic SI-prefix
    rescaling (so 30 µm stays "30 um" rather than becoming "3e-05 um").

    Example:
        >>> format_value(3e-05, 'um')
        '30 um'
    """
    base_magnitude = ureg.parse_expression(unit).to_base_units().magnitude
    return f"{value / base_magnitude:g} {unit}"

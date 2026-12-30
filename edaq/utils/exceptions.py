"""
Custom exceptions for EDA-Q.

All EDA-Q exceptions inherit from EDAQError.
"""


class EDAQError(Exception):
    """Base exception for all EDA-Q errors."""

    pass


class ComponentError(EDAQError):
    """Base exception for component-related errors."""

    pass


class ComponentNotFoundError(ComponentError):
    """Raised when a component cannot be found."""

    pass


class NameConflictError(ComponentError):
    """Raised when a component name already exists."""

    pass


class ParameterError(EDAQError):
    """Base exception for parameter-related errors."""

    pass


class ParameterValidationError(ParameterError):
    """Raised when parameter validation fails."""

    pass


class GeometryError(EDAQError):
    """Base exception for geometry-related errors."""

    pass


class RenderError(EDAQError):
    """Base exception for rendering errors."""

    pass


class PortError(EDAQError):
    """Base exception for port-related errors."""

    pass


class PortNotFoundError(PortError):
    """Raised when a port cannot be found."""

    pass

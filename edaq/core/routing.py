"""Structural interface required from a route adapter by export and verification."""

from typing import Protocol, runtime_checkable


@runtime_checkable
class RoutedComponent(Protocol):
    name: str
    chip: str
    role: str
    terminals: dict
    package_ports: list
    points: list
    width: float
    gap: float
    radius: float
    centerline_points: list
    launcher_style: str
    target: str
    target_terminal: str

    def get_length(self) -> float: ...

    def add_terminal(self, *args, **kwargs): ...

    def update_options(self, **options): ...

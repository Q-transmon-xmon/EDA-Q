"""Compatibility imports for the former plugin components."""

from edaq.devices.qpdk_component import QPDKComponent as NativeComponent
from edaq.pdk.qpdk import export_qpdk_layout


def write_masks(design, directory):
    for extension in ("gds", "oas"):
        export_qpdk_layout(design, directory / f"layout.{extension}")


__all__ = ["NativeComponent", "write_masks"]

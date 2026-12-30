"""
Base class for all renderers.
"""

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from edaq.core.design import Design

from edaq.utils.logger import get_logger

logger = get_logger(__name__)


class RendererBase(ABC):
    """
    Abstract base class for all renderers.

    Renderers convert a Design object into various output formats:
    - GDS (GDSII layout)
    - Matplotlib (visualization)
    - HFSS (Ansys simulation)
    - COMSOL (FEM simulation)
    - etc.

    Example:
        >>> class MyRenderer(RendererBase):
        ...     def render(self):
        ...         # Implementation
        ...         pass
    """

    def __init__(self, design: "Design", **options):
        """
        Initialize renderer.

        Args:
            design: Design object to render
            **options: Renderer-specific options
        """
        self.design = design
        self.options = options

    @abstractmethod
    def render(self) -> Any:
        """
        Render the design.

        Returns:
            Renderer-specific output object

        Raises:
            NotImplementedError: If not implemented by subclass
        """
        raise NotImplementedError(f"{self.__class__.__name__} must implement render() method")

    def export(self, filepath: str) -> None:
        """
        Export rendered output to file.

        Args:
            filepath: Output file path

        Note:
            Default implementation calls render() and attempts to save.
            Override for custom export behavior.
        """
        output = self.render()

        # Try to save if output has a save/write method
        if hasattr(output, "write_gds"):
            output.write_gds(filepath)
        elif hasattr(output, "savefig"):
            output.savefig(filepath)
        elif hasattr(output, "save"):
            output.save(filepath)
        else:
            raise NotImplementedError(f"{self.__class__.__name__} must implement export() method")

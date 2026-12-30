"""PDK-backed device, coupler and route model registration."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ComponentModel:
    component_class: type
    process_model: str
    defaults: dict = field(default_factory=dict)
    primitives: tuple[str, ...] = ()

    def create(self, design, name, **options):
        design.pdk.technology.require_model(self.process_model)
        values = {**self.defaults, **options}
        from edaq.core.parameters import Param

        parameters = {
            key
            for cls in self.component_class.__mro__
            for key, value in vars(cls).items()
            if isinstance(value, Param)
        }
        unknown = set(values) - parameters
        if unknown:
            raise ValueError(f"{name}: unsupported model options {sorted(unknown)}")
        return design.add_component(self.component_class, name, **values)


class ComponentLibrary:
    """Names are configuration identifiers; classes remain ordinary Component subclasses.

    Import adapters register models and translate their own parameters/terminals.
    The compiler never infers physical compatibility from the inheritance tree.
    """

    def __init__(self):
        self.devices = {}
        self.couplers = {}
        self.routes = {}

    def register_device(self, name, model):
        if name in self.devices:
            raise ValueError(f"Device model already registered: {name}")
        self.devices[name] = model

    def register_coupler(self, name, factory):
        if name in self.couplers:
            raise ValueError(f"Coupler model already registered: {name}")
        self.couplers[name] = factory

    def register_route(self, name, factory):
        """Register factory(design, name, **route_options) -> RoutedComponent."""
        if name in self.routes:
            raise ValueError(f"Route model already registered: {name}")
        self.routes[name] = factory

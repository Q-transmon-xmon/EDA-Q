"""Qualified device adapters for the present layout backend."""

from edaq.devices.library import ComponentLibrary, ComponentModel


def default_library():
    from edaq.elements.couplers.resolved import FloatingBridge, ResolvedSQUIDBridge, bridge_factory
    from edaq.elements.qubits.contract_island import ContractIsland
    from edaq.elements.qubits.fixed_coupling import FixedCouplingQubit
    from edaq.elements.qubits.qf36_qubit import QF36Qubit
    from edaq.layout.routing import cpw_route_factory

    library = ComponentLibrary()
    for name, cls in (
        ("qfoundry.squid", QF36Qubit),
        ("qfoundry.fixed_qubit", FixedCouplingQubit),
        ("test.island", ContractIsland),
    ):
        primitives = (
            ("capacitor_islands", "junction")
            if name.startswith("qfoundry.")
            else ("capacitor_islands",)
        )
        library.register_device(name, ComponentModel(cls, name, primitives=primitives))
    library.register_coupler("floating_bridge", bridge_factory(FloatingBridge, "floating_bridge"))
    library.register_coupler("squid_bridge", bridge_factory(ResolvedSQUIDBridge, "squid_bridge"))
    library.register_route("cpw", cpw_route_factory)
    return library

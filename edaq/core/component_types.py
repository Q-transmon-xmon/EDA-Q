"""
Component type abstractions defining operational interfaces.

These intermediate classes sit between Component and concrete implementations,
defining the contact point contracts for different device roles.
"""

from abc import abstractmethod

from edaq.core.component import Component
from edaq.core.parameters import Param


class Qubit(Component):
    """
    Base class for all qubit components.

    All qubits share a common operational interface:
    - drive: microwave drive line for single-qubit gates
    - flux: DC/low-frequency flux bias line, only for tunable implementations
    - readout: connection to readout resonator

    Optionally, qubits may expose coupler contact points when connected
    to neighbors via tunable couplers. The topology layer determines
    which coupler points are active.

    Subclasses define specific geometries (Transmon, Xmon, Fluxonium, etc.)
    and expose only the capabilities they physically implement. Compilation uses
    typed terminals; inheritance alone does not establish electrical compatibility.
    """

    @abstractmethod
    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """
        Return contact points for qubit control and readout.

        Required keys:
            - "drive": Microwave drive line attachment point
            - "flux": Flux bias line attachment point
            - "readout": Readout resonator coupling point

        Optional keys (determined by topology):
            - "coupler_N": North neighbor coupler (if connected)
            - "coupler_E": East neighbor coupler (if connected)
            - "coupler_S": South neighbor coupler (if connected)
            - "coupler_W": West neighbor coupler (if connected)

        Returns:
            Dictionary of contact point names to (x, y) coordinates in meters.
        """
        pass


class Resonator(Component):
    """
    Base class for all resonator components.

    Resonators typically have two contact points:
    - input: Signal input (e.g., from feedline or qubit)
    - output: Signal output (e.g., to amplifier chain)

    Common parameter for all resonators:
        target_frequency: Design target frequency for the resonator mode.
    """

    target_frequency = Param("Frequency", "Target resonance frequency", default="7GHz")

    @abstractmethod
    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """
        Return contact points for resonator coupling.

        Required keys:
            - "input": Input coupling point
            - "output": Output coupling point (or "qubit" for readout resonators)

        Returns:
            Dictionary of contact point names to (x, y) coordinates in meters.
        """
        pass


class TransmissionLine(Component):
    """
    Base class for transmission line components (CPW, stripline, etc.).

    Transmission lines connect two points with controlled impedance.
    """

    @abstractmethod
    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """
        Return transmission line endpoints.

        Required keys:
            - "start": Starting point
            - "end": Ending point

        Returns:
            Dictionary of contact point names to (x, y) coordinates in meters.
        """
        pass


class Coupler(Component):
    """
    Base class for coupler components.

    Couplers mediate interaction between two qubits and typically expose:
    - qubit_A: Capacitive coupling to first qubit
    - qubit_B: Capacitive coupling to second qubit
    - flux: Optional flux bias line, only when the device is tunable
    """

    @abstractmethod
    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """
        Return coupler contact points.

        Required keys:
            - "qubit_A": Coupling point to first qubit
            - "qubit_B": Coupling point to second qubit
            - "flux": Flux bias line attachment point

        Returns:
            Dictionary of contact point names to (x, y) coordinates in meters.
        """
        pass


class Launcher(Component):
    """
    Base class for signal launchers / wire bond pads.

    Launchers provide the interface between on-chip CPW and external
    connections (wire bonds, flip-chip bumps, etc.).
    """

    @abstractmethod
    def get_contact_points(self) -> dict[str, tuple[float, float]]:
        """
        Return launcher contact point.

        Required keys:
            - "cpw": On-chip CPW attachment point

        Returns:
            Dictionary of contact point names to (x, y) coordinates in meters.
        """
        pass

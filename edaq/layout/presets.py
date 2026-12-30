"""Compatibility array preset: topology selection and explicit physical placement."""

from edaq.topology.spec import CouplingSpec, DeviceSpec, TopologySpec


def rectangular_topology(
    rows=6, columns=6, *, qubit="qfoundry.squid", coupler="squid_bridge", pitch=3e-3
):
    if rows < 1 or columns < 1 or int(rows) != rows or int(columns) != columns or pitch <= 0:
        raise ValueError("Array dimensions must be positive integers and pitch must be positive")
    devices, edges, placement = [], [], {}
    for row in range(rows):
        for col in range(columns):
            name = f"Q{row * columns + col:02d}"
            devices.append(DeviceSpec(name, qubit))
            placement[name] = ((col - (columns - 1) / 2) * pitch, (row - (rows - 1) / 2) * pitch)
            for valid, tag, other in (
                (col < columns - 1, "H", row * columns + col + 1),
                (row < rows - 1, "V", (row + 1) * columns + col),
            ):
                if valid:
                    edges.append(CouplingSpec(f"C{tag}{row}_{col}", name, f"Q{other:02d}", coupler))
    return TopologySpec(tuple(devices), tuple(edges)), placement

"""Adapter for the optional QSuperCircuit product and labelled-query solvers."""

import math
from importlib.metadata import PackageNotFoundError, version

import networkx as nx
import numpy as np

from edaq.interfaces.analysis import BackendUnavailable, Quantity

from ._spectrum import (
    _E,
    _H,
    check_options,
    integer,
    junction_amplitude,
    local_hamiltonian,
    matrices,
)


def _engine_version():
    try:
        return version("qsupercircuit")
    except PackageNotFoundError:
        return "source-checkout"


def _spec(model, coordinates="node"):
    try:
        from qsupercircuit.model.netlist import CircuitSpec, Element
    except ImportError as exc:
        raise BackendUnavailable(
            "Install the QSuperCircuit checkout in this Python environment for multimode or labelled circuit studies"
        ) from exc
    # The upstream zero-pi transformation is selected by name. Bind it to physical
    # connectivity, never to a user-supplied design name.
    branches = model.elements
    if coordinates == "zero_pi":

        def pairs(kind):
            return {tuple(sorted((b.u, b.v))) for b in branches if b.kind == kind}

        if (
            len(model.node_names) != 3
            or pairs("J") != {(0, 1), (2, 3)}
            or pairs("L") != {(0, 2), (1, 3)}
        ):
            raise ValueError("zero_pi coordinates require junctions 0–1/2–3 and inductors 0–2/1–3")
    elif coordinates != "node":
        raise ValueError("Unknown circuit coordinates")
    return CircuitSpec(
        "zero_pi" if coordinates == "zero_pi" else "edaq_circuit",
        tuple(Element(b.kind, b.u, b.v, b.value.value) for b in branches),
        offset_charge=math.remainder(model.offset_charge, 1),
        source=model.source,
        junction_fluxes=tuple(b.flux for b in branches if b.kind == "J"),
    )


def _mixed_grounded_product(model, primitive, local):
    from qsupercircuit.solvers.product_basis import ProductHamiltonian, ProductTerm

    eigh = np.linalg.eigh

    cap, _, stiffness, _ = matrices(model)
    ec = _E**2 / (2 * _H * 1e9) * np.linalg.inv(cap)
    el = (_H / (4 * np.pi * _E)) ** 2 * np.diag(stiffness) / (_H * 1e9)
    energies, charges = [], []
    for axis, inductive in enumerate(el):
        junctions = [b for b in model.elements if b.kind == "J" and axis + 1 in (b.u, b.v)]
        hamiltonian, charge = local_hamiltonian(
            ec[axis, axis],
            inductive,
            junction_amplitude(junctions),
            model.offset_charge,
            primitive if inductive else min(primitive, 60),
        )
        energy, vectors = eigh(hamiltonian)
        energy, vectors = energy[:local], vectors[:, :local]
        energies.append(energy)
        charges.append(vectors.conj().T @ charge @ vectors)
    terms = [
        ProductTerm(8 * ec[i, j], {i: charges[i], j: charges[j]})
        for i in range(len(el))
        for j in range(i)
        if ec[i, j]
    ]
    return ProductHamiltonian(energies, terms, charges, [None] * len(el), None, 0.0)


def product_spectrum(model, options, levels):
    coordinates = options.pop("coordinates", "node")
    spec = _spec(model, "zero_pi" if coordinates == "symmetric_zero_pi" else coordinates)
    if coordinates == "symmetric_zero_pi":
        from qsupercircuit.solvers.symmetric_zero_pi import solve

        if any(spec.junction_fluxes) or model.offset_charge:
            raise ValueError("Symmetric zero-pi reference requires zero bias")
        cutoff = integer(options, "cutoff", 100, 2)
        charge_cutoff = integer(options, "charge_cutoff", 28)
        check_options(options)
        if levels >= (2 * charge_cutoff + 1) * cutoff:
            raise ValueError("Increase the zero-pi basis for the requested levels")
        result = solve(spec, cutoff, levels=levels, options={"charge_cutoff": charge_cutoff})
        return result["energies_ghz"], {
            "method": result["reference_kind"],
            "engine_version": _engine_version(),
            "cutoff": cutoff,
            "charge_cutoff": charge_cutoff,
            "basis_dimension": result["dimension"],
        }
    from qsupercircuit.solvers.product_basis import build_product

    primitive = integer(options, "cutoff", 60, 2)
    local = integer(options, "local_levels", 12, 2)
    limit = integer(options, "max_dimension", 262144)
    check_options(options)
    potential = nx.Graph()
    potential.add_nodes_from(spec.nodes)
    potential.add_edges_from((b.u, b.v) for b in model.elements if b.kind != "C")
    if not nx.is_connected(potential):
        raise ValueError(
            "Product solver requires one connected restoring network or grounded islands"
        )
    floating = 0 not in potential
    if floating and model.offset_charge:
        raise ValueError("Floating solver uses the fixed zero-total-charge sector at zero offset")
    count = len(spec.nodes) - int(floating)
    dimension = local**count
    if dimension > limit or levels > dimension - 2:
        raise ValueError("Requested levels or product dimension exceed the chosen basis or budget")
    if local > min(primitive, 121):
        raise ValueError("Local basis must fit within the primitive basis")
    restoring = [b for b in spec.elements if b.kind != "C"]
    inductive_nodes = {max(b.u, b.v) for b in restoring if b.kind == "L"}
    mixed_grounded = (
        coordinates == "node"
        and 0 < len(inductive_nodes) < count
        and all(min(b.u, b.v) == 0 for b in restoring)
    )
    if model.offset_charge and (coordinates == "zero_pi" or inductive_nodes and not mixed_grounded):
        raise ValueError("Nonzero offset charge requires supported physical compact coordinates")
    product = (
        _mixed_grounded_product(model, primitive, local)
        if mixed_grounded
        else build_product(spec, primitive=primitive, local=local)
    )
    energies, _ = product.solve(levels=levels)
    return energies, {
        "method": "mixed_grounded_product" if mixed_grounded else "qsupercircuit_product",
        "engine_version": _engine_version(),
        "basis_dimension": product.dimension,
        "dynamic_modes": count,
        "cyclic_modes_removed": int(floating),
        "local_levels": local,
        "cutoff": primitive,
    }


def labelled(model, study, settings):
    spec = _spec(model)
    from qsupercircuit import queries

    junctions = [b for b in spec.elements if b.kind == "J"]
    grounded = {max(b.u, b.v) for b in junctions if min(b.u, b.v) == 0}
    if (
        any(b.kind == "L" for b in spec.elements)
        or any(min(b.u, b.v) for b in junctions)
        or grounded != set(spec.nodes)
    ):
        raise ValueError("Labelled queries require local grounded transmons coupled by capacitance")
    kinds = {
        cls.kind: cls
        for cls in (
            queries.Frequency,
            queries.Anharmonicity,
            queries.StaticZZ,
            queries.TransitionFrequency,
            queries.TransitionStrength,
        )
    }
    observables = []
    for item in study["outputs"]:
        fields = dict(item["fields"])
        for key in ("initial", "final"):
            if key in fields:
                fields[key] = queries.State(**fields[key])
        observables.append(kinds[item["kind"]](**fields))
    query = queries.DesignQuery(
        spec,
        tuple(study["qubits"]),
        tuple(observables),
        {k: queries.Tolerance(**v) for k, v in study["tolerances"].items()},
    )
    raw = queries.execute_task_driven_query_v2(query, **settings)
    outputs = {k: Quantity(float(v), raw["units"][k]) for k, v in raw["outputs"].items()}
    return outputs, {
        "method": "qsupercircuit_query_v2",
        "engine_version": _engine_version(),
        **{k: v for k, v in raw.items() if k not in ("outputs", "units")},
    }

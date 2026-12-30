"""Logical topology definitions, original EDA-Q semantics and model boundaries."""

import networkx as nx
import pytest

from edaq.layout.placement import place_topology
from edaq.topology import (
    TopologyGraph,
    custom_topology,
    default_algorithms,
    from_edaq_options,
    generate_topology,
    original_edaq_algorithm,
)


def test_custom_topology_edit_roundtrip_and_logical_units(tmp_path):
    graph = custom_topology(positions={"a": (0, 0), "b": (1, 0), "c": (1, 1)}, edges=[("a", "b")])
    changed = graph.add_edges([("b", "c")]).remove_edge("b", "a")
    assert graph.edges == (("a", "b"),)
    assert changed.edges == (("b", "c"),)
    path = tmp_path / "topology.json"
    changed.save(path)
    assert TopologyGraph.load(path) == changed
    assert place_topology(changed, pitch=2e-3)["a"] == (-1e-3, -1e-3)
    assert changed.positions["b"] == (1, 0)


@pytest.mark.parametrize("count,rows,columns", [(5, None, None), (7, 2, 4), (1, 1, 1), (36, 6, 6)])
def test_grid_exact_size_and_original_nearest_neighbor_semantics(count, rows, columns):
    graph = generate_topology(qubits_num=count, rows=rows, columns=columns)
    assert len(graph.nodes) == count
    assert all(
        sum(abs(x - y) for x, y in zip(graph.positions[a], graph.positions[b], strict=True)) == 1
        for a, b in graph.edges
    )
    if count == 36:
        assert len(graph.edges) == 60


def test_seeded_random_connected_and_batch_edges():
    args = dict(rows=3, columns=3, edges="connected", edge_count=9, seed=42)
    graph = generate_topology(**args)
    assert graph == generate_topology(**args)
    physical = nx.Graph()
    physical.add_nodes_from(graph.nodes)
    physical.add_edges_from(graph.edges)
    assert len(graph.edges) == 9 and nx.is_connected(physical)
    empty = generate_topology(rows=2, columns=3, edges="none")
    assert len(empty.add_grid_edges(rows=[0], columns=[1]).edges) == 3


def test_legacy_options_and_algorithm_adapter_share_the_same_graph():
    options = {"positions": {"q0": (0, 0), "q1": (1, 0)}, "edges": [("q0", "q1")]}
    graph = from_edaq_options(options)
    registry = default_algorithms()
    registry.register("original_edaq", original_edaq_algorithm(lambda **kw: options))
    result = registry.generate("original_edaq", input_name="test")
    assert result.nodes == graph.nodes and result.edges == graph.edges
    assert result.provenance["mode"] == "algorithm"
    assert len(generate_topology("hex", cells=1).nodes) == 6
    assert len(generate_topology("hex", cells=1).edges) == 6


def test_invalid_topology_and_insufficient_capacity_fail_early():
    with pytest.raises(ValueError, match="Duplicate undirected"):
        custom_topology(nodes=["a", "b"], edges=[("a", "b"), ("b", "a")])
    with pytest.raises(ValueError, match="capacity"):
        generate_topology(qubits_num=7, rows=2, columns=3)
    with pytest.raises(ValueError, match="edge count"):
        generate_topology(rows=2, columns=2, edges="connected", edge_count=2)
    assert len(set(place_topology(custom_topology(nodes=["a", "b"])).values())) == 2


def test_coordinate_free_topology_preserves_connections_and_node_order():
    from edaq.layout import infer_grid_positions

    base = generate_topology(rows=2, columns=3)
    source = custom_topology(nodes=tuple(reversed(base.nodes)), edges=base.edges)
    placed = infer_grid_positions(source)
    assert source.positions == {}
    assert placed.nodes == source.nodes and placed.edges == source.edges
    assert placed == infer_grid_positions(source)
    assert len(set(placed.positions.values())) == 6
    for a, b in source.edges:
        assert (
            sum(abs(x - y) for x, y in zip(placed.positions[a], placed.positions[b], strict=True))
            == 1
        )
    triangle = custom_topology(nodes=["a", "b", "c"], edges=[("a", "b"), ("b", "c"), ("c", "a")])
    with pytest.raises(ValueError, match="non-grid"):
        infer_grid_positions(triangle)


def test_qasm_interaction_synthesis_is_seeded_and_grid_routable(tmp_path):
    pytest.importorskip("qiskit")
    path = tmp_path / "design.qasm"
    path.write_text(
        'OPENQASM 2.0; include "qelib1.inc"; qreg q[3]; qreg r[1]; cx q[0],r[0]; cx r[0],q[2]; barrier q,r;'
    )
    graph = generate_topology("qasm", path=str(path), seed=11)
    assert graph == generate_topology("qasm", path=str(path), seed=11)
    assert len(graph.nodes) == 4 and graph.provenance["cx_interactions"] == 2
    assert graph.provenance["weighted_extra_hops"] <= graph.provenance["initial_extra_hops"]
    network = nx.Graph(graph.edges)
    assert nx.has_path(network, "q0", "q3") and nx.has_path(network, "q3", "q2")

<p align="center">
  <img src="docs/images/edaq.png" width="100%" alt="EDA-Q · Superconducting chip design and automation">
</p>

<p align="center">
  <a href="https://github.com/Q-transmon-xmon/EDA-Q/releases/tag/v4.0.0"><img alt="EDA-Q 4.0.0" src="https://img.shields.io/badge/EDA--Q-4.0.0-263d64?style=flat-square"></a>
  <a href="pyproject.toml"><img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3572a5?style=flat-square"></a>
  <a href="docs/desktop.md"><img alt="Desktop Qt 6" src="https://img.shields.io/badge/Desktop-Qt_6-00867d?style=flat-square"></a>
  <a href="plugins/flipchip_v1/README.md"><img alt="PDK Flip-Chip V1" src="https://img.shields.io/badge/PDK-Flip--Chip_V1-644a9e?style=flat-square"></a>
  <a href="LICENSE"><img alt="Code license MIT" src="https://img.shields.io/badge/Code-MIT-36455b?style=flat-square"></a>
</p>

<p align="center">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a>
  <br>
  <a href="#ai-assisted-design-and-development">AI workflows</a>　·　<a href="#q36-design-demo">Video</a>　·　<a href="#quick-start">Quick start</a>　·　<a href="docs/desktop.md">Workbench</a>　·　<a href="tutorials/README.md">Notebooks</a>　·　<a href="plugins/flipchip_v1/README.md">Process kit</a>　·　<a href="docs/agents/clients.md">Agents</a>　·　<a href="CONTRIBUTING.md">Contribute</a>
</p>

# EDA-Q

**Start with a graph of qubits and couplers.** Map its nodes and edges to devices, place and route them under a process profile, then export GDSII and OASIS masks. At any stage, work on a single device to study its spectrum, compare geometries or prepare a local electromagnetic model.

The native Qt workbench and Python API share design modules. Edit a topology interactively, save its project file and rebuild the layout from a script.

[![EDA-Q workbench showing two dies, the selected qubit and connectivity checks](docs/images/workbench-light.png)](docs/desktop.md)

## AI-assisted design and development

**Work in the agent you already use.** EDA-Q provides [setup paths for 12 clients](docs/agents/clients.md), including Codex, Claude Code, OpenCode, ZCode, DeepSeek Harness and Kimi Code. They share one source map, coding conventions, regression commands and notebook requirements. Some clients discover these instructions automatically. Others can load them from your first prompt. We track client setup separately from end-to-end tests.

**Take a design across tools.** The Python tool API, JSON CLI and MCP server share validation and result formats. Adapters connect Qiskit Metal (Quantum Metal), KQCircuits, SQDMetal, QFoundry and QPDK with the layout flow. KLayout reads masks and runs configured process checks. Ansys, COMSOL and Palace provide electromagnetic backends. We have exercised both CLI and MCP calls, built a layout, read back GDSII and OASIS, and run a native COMSOL solve. [Try the workflow](#connect-an-agent-and-build-a-layout)

**Learn from verified repairs.** Verifier uses recent failures to reorder checks and add targeted follow-up tests. When a capacitor was given an inductance unit, it moved the units check forward and requested an independent calculation in SI units. Harness kept the correction and its evidence across sessions. A correction becomes a recommendation after it works on two distinct inputs. A counterexample can withdraw it. [Replay the experiment](#verify-and-reuse-a-correction)

**Tune a physical parameter.** In the QSteer demonstration, a language model proposed geometry changes, EDA-Q evaluated the candidate, and the next proposal used the solver feedback. [Run a tuning study](#tune-geometry-with-qsteer)

**Review against a versioned process.** The Flip-Chip V1 PDK Skill guides an agent through resonator orientation and readout parameters, routing clearances, indium bumps, pads and die alignment. The review ties each finding to the layout and its verification evidence. [Use the PDK Skill](#review-a-design-with-the-pdk-skill)

## Quick start

[Download the v4.0.0 source](https://github.com/Q-transmon-xmon/EDA-Q/releases/download/v4.0.0/EDA-Q-v4.0.0-source.zip) or clone the repository, activate a Python 3.10+ virtual environment and run these commands from the repository root. Python 3.12 is a good starting point.

```sh
python -m pip install -e ".[desktop]"
python -m edaq.desktop
```

Click **EN** at the upper right to switch to English. In the editable 3 × 3 example, press **F5** to build the layout, **F6** to inspect masks and **Ctrl+S** to save the project. Select a device and press **F9** to study it. The default profile is for geometry and workflow validation.

| Task | Install from source | Guide |
| --- | --- | --- |
| Python API | `python -m pip install -e .` | [Circuit analysis](examples/18_equivalent_circuit.py) |
| 3D assembly, exploded view and sections | `python -m pip install -e ".[desktop-3d]"` | Press **4** on a desktop with OpenGL |
| Interactive tutorials | `python -m pip install -e ".[notebook,qfoundry]"` | [11 notebooks and optional dependencies](tutorials/README.md) |
| CLI and MCP tools | `python -m pip install -e ".[agent]"` | [Agent setup](docs/agents/clients.md) |

## Q36 design demo

Follow Q14 from a 6 × 6 topology through circuit analysis, flux tuning, resonator optimization and a comparison of saved Palace solutions. The demo then shows routing, four targeted design checks and mask readback. This shared XY/Z control design has 138 nets. The bundled reference below uses a different routing configuration.

[![Q36 design demo with English captions, from topology and bias tuning through mask export](docs/images/q36-demo-en.gif)](https://github.com/Q-transmon-xmon/EDA-Q/releases/download/v4.0.0/EDA-Q-Q36-EN.mp4)

**[Download the English video](https://github.com/Q-transmon-xmon/EDA-Q/releases/download/v4.0.0/EDA-Q-Q36-EN.mp4)** · [English subtitles](https://github.com/Q-transmon-xmon/EDA-Q/releases/download/v4.0.0/EDA-Q-Q36-EN.srt) · [中文版](https://github.com/Q-transmon-xmon/EDA-Q/releases/download/v4.0.0/EDA-Q-Q36-ZH.mp4)　 1080p · 1 min 03 s · No audio

## Inspect a 36-qubit flip-chip design

Run `python -m edaq.desktop --q36` or choose **Analyze → Q36 design review**. Both the source archive and wheel include the **Flip-Chip V1** snapshot.

Select Q14 to see its four neighbors. A target transition frequency of 4.55 GHz gives a bias near 0.16323 Φ₀ in the symmetric SQUID model. Compare archived Palace capacitance matrices at two finite element orders, then explore the nominal results for four readout variants.

> The reference has 36 qubits, 60 couplers, 174 nets and 3,307 bump pairs. Bias tuning leaves the original masks unchanged. The carrier has 89 recorded `BASE_WIDTH` markers. Rechecking requires the KLayout executable. This reference has no fabrication approval.

## Build a layout in Python

Run the following in the desktop environment. It uses the built-in reference devices and writes to your home directory.

```python
from pathlib import Path
from edaq.export import export_compiled
from edaq.layout import build_layout, place_topology
from edaq.pdk.providers import ReferenceTestProvider
from edaq.topology import generate_topology

graph = generate_topology(
    "grid", rows=2, columns=3, edges="connected", edge_count=5, seed=42
)
topology = graph.select_models(qubit="test.island", coupler="floating_bridge")
design = build_layout(
    topology, place_topology(graph, pitch=3e-3),
    pdk=ReferenceTestProvider(), name="grid_2x3",
)

output = Path.home() / "edaq-examples" / "grid_2x3"
output.mkdir(parents=True, exist_ok=True)
graph.save(output / "topology.json")
export_compiled(design, output)
print(output)
```

[Topology and readback example](examples/11_topology_design.py) · [Routing](tutorials/05_layout_routing.ipynb) · [End-to-end workflow](tutorials/07_full_workflow.ipynb)

## Devices and process data

EDA-Q provides adapters for QFoundry, Quantum Metal, SQDMetal, KQCircuits and Quantum RF PDK. The [64-qubit workflows](plugins/flipchip_v1/README.md) use the same connectivity with different native device geometries. Libraries have individual dependencies and licensing terms. See [supported configurations](README_v4.md).

Flip-Chip V1 identifies the process profile. The bundled resource version is `sc-chip-pdk 0.1`. Use `FlipChipV1Provider(path)` for an external snapshot or inspect the bundled data directly.

```python
from edaq.pdk.flipchip_v1 import bundled_flipchip_v1

with bundled_flipchip_v1() as pdk:
    print(pdk.technology.name, pdk.process_fingerprint)
    print(pdk.qualification()["reference36"]["carrier_screening_markers"])
    variant = pdk.readout_reference("side-filter")
    q14 = next(r for r in variant["electrical"] if r["q"] == "Q14" and r["gap_um"] == 10)
    print(round(q14["loaded_readout_GHz"], 3), "GHz")
```

## Analysis and automation

[Equivalent circuits](tutorials/02_equivalent_circuit.ipynb) cover energy spectra, loss budgets and coherence times. [EM adapters](tutorials/04_electromagnetics.ipynb) prepare models and read back results for Ansys HFSS/Q3D, COMSOL and Palace. Native solves require separately installed software and applicable licenses. [QSteer](tutorials/11_joint_optimization.ipynb) compares parameter proposals under a solver budget.

## Connect an agent and build a layout

For a coding task, open the repository root and try this prompt in your client.

> Read AGENTS.md. Locate the grid generator, add a regression test for the connectivity of a 2 × 3 grid, run the relevant tests and report whether the topology tutorial needs an update.

For design tasks, use the same virtual environment as the desktop. Run these commands from the checkout.

```sh
python -m pip install -e ".[agent,desktop]"
edaq-agent list
edaq-agent call edaq_capabilities
edaq-agent call edaq_project_inspect --input examples/agents/inspect.json
python -m examples.agents.layout
```

The [Python example](examples/agents/layout.py) adds a reference profile to a copy of the six-qubit project, builds the masks and independently reads back both formats. It prints the project revision and connectivity identifiers and writes to a fresh directory under `~/edaq-examples`. Check the physical result's `passed` field as well as the call's `ok` field.

For MCP, configure a local stdio server with your virtual environment's Python executable and the arguments `-m edaq.agent.cli mcp`. Set the working directory to the repository for the project inspection example. Ask the agent to call `edaq_capabilities`, then `edaq_project_inspect` with `{"project":"examples/projects/grid_2x3.json"}`. [Client setup and test coverage](docs/agents/clients.md)

### Select a backend and inspect evidence

Use the capabilities response to check installed modules, configured paths and registered backends. Pick a compatible profile for `edaq_layout_build`. For a supported process deck, configure `EDAQ_KLAYOUT_EXECUTABLE` and request `"run_drc": true`. Connectivity checks and process DRC answer different questions.

Adapters map device parameters, layers, ports, materials, packaging and process rules into shared engineering and analysis models. A new project backend can register through [`edaq.project_backends`](edaq/pdk/registry.py). SQDMetal is available through its device adapter. The capabilities list reports standalone project backends separately.

For a native electrostatic example, install the COMSOL extra and [point `EDAQ_AGENT_WORKSPACE` to a writable directory outside the repository](docs/agents/clients.md#test-coverage). Use a fresh workspace for each run.

```sh
python -m pip install -e ".[agent,comsol]"
edaq-agent call edaq_em_solve --input examples/agents/plate_pair_comsol.json
```

The agent tool currently accepts the `plate_pair` template. To change solvers, copy the [request](examples/agents/plate_pair_comsol.json), select `ansys` or `palace` in `backend`, set a new `output`, and install the corresponding extra and solver. Check units, request ID, backend and native evidence. The result includes the engineering revision in `context.revision`. Together these fields let an agent trace a calculation back to its inputs before proceeding to circuit analysis or optimization. For arbitrary device and package models use the [Python EM workflow](tutorials/04_electromagnetics.ipynb).

## Verify and reuse a correction

```sh
edaq-agent call edaq_harness_plan --input examples/agents/harness_lc.json
edaq-agent call edaq_harness_run --input examples/agents/harness_lc.json
```

The example checks a 100 fF, 10 nH circuit against 5.0329 GHz. Inspect `check_order`, `findings` and `run_id`. After a failed run, keep the target and tolerance fixed and send the failed ID as `retry_of` with the corrected input. Start a second session in the same workspace and call `edaq_harness_plan` again to inspect the playbook.

[Notebook 08](tutorials/08_other.ipynb) walks through the unit error, SI recalculation and two-input promotion. To exercise cross-session reuse and withdrawal on contradictory evidence, install `.[dev,agent]` and run `python -m pytest -o addopts= -q tests/unit/test_agent_harness.py`.

## Tune geometry with QSteer

Start with the offline strategy replay in [Notebook 11](tutorials/11_joint_optimization.ipynb). For a live study, configure COMSOL 6.3 and the original QSteer chat client on `PYTHONPATH`. Replace `MODEL_ID` with your configured model and choose a new output directory.

```sh
python -m examples.qsteer_em --output ../edaq-runs/shunt --max-trials 3 --qsteer-model MODEL_ID
```

The [study](examples/qsteer_em.py) varies the shunt width, compares two mesh resolutions and computes the transition frequency against a 5 GHz target. Inspect each trial in `run.json`. Omitting `--qsteer-model` selects a fixed candidate sequence and still runs COMSOL.

## Review a design with the PDK Skill

Open the [Flip-Chip V1 Skill](.agents/skills/flipchip-v1-pdk/SKILL.md) from the checkout. In a client with skill discovery, select `flipchip-v1-pdk`. Other clients can read the same file. Try the following request.

> Use Flip-Chip V1. Compare Q14 in axial-direct and side-filter at a 10 µm die gap. Report the resonator orientation, length, loaded frequency and coupling for each. Check the actual mask set for route spacing, indium bumps, pads and die alignment. Give the process fingerprint and the source of each finding. Mark missing evidence as unresolved.

Use [the process handbook](plugins/flipchip_v1/handbook.md) and [variant reports](plugins/flipchip_v1/README.md) to cross-check the response. Keep each variant's electrical results tied to its own geometry.

## Contributing and licensing

See the [contribution guide](CONTRIBUTING.md) and [testing instructions](docs/development/testing.md). Please include a minimal reproducible example when [reporting an issue](https://github.com/Q-transmon-xmon/EDA-Q/issues).

[Earlier releases](https://github.com/Q-transmon-xmon/EDA-Q/releases/tag/v3.1.0) and the [original project credits](https://github.com/Q-transmon-xmon/EDA-Q/tree/8bbab1a99c75b147a747c5244955057ed418cf0b#key-project-leaders) remain available. See the [original copyright notice](COPYRIGHT.md) for Apache-2.0 material.

New EDA-Q v4 code is distributed under the [MIT License](LICENSE). Process data, device libraries, model weights and third-party dependencies retain their own terms. Review the [desktop distribution notes](docs/desktop_distribution.md) before redistributing a bundled runtime.

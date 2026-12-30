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
  <a href="README.md">English</a> · <strong>简体中文</strong>
  <br>
  <a href="#ai-如何参与设计与开发">智能化</a>　·　<a href="#q36-设计演示">视频演示</a>　·　<a href="#快速开始">快速开始</a>　·　<a href="docs/desktop.md">桌面工作台</a>　·　<a href="tutorials/README.md">分步教程</a>　·　<a href="plugins/flipchip_v1/README.md">工艺与器件库</a>　·　<a href="docs/agents/README.md">智能体接口</a>　·　<a href="CONTRIBUTING.md">参与开发</a>
</p>

# EDA-Q

**从量子比特之间的连接关系出发，设计一枚超导量子芯片。** 在 EDA-Q 中，你可以先画出拓扑，给节点和耦合边选配器件，再按工艺规则完成布局布线，导出 GDSII 和 OASIS。设计中途也能单独选取一个量子比特，计算能谱、比较候选尺寸，或将局部结构提交给电磁求解器。

桌面工作台、Python 脚本和智能体共用设计模块。你可以在界面中修改拓扑，保存工程，再用脚本重建版图、检查连通性并比较不同工艺配置。

[![EDA-Q 原生桌面工作台，双片版图、器件属性与检查结果](docs/images/workbench.png)](docs/desktop.md)

<p align="center"><a href="docs/images/workbench.png">中文 · 深色</a>　/　<a href="docs/images/workbench-light.png">English · Light</a>　/　<a href="docs/desktop.md#三维结构与层栈">三维装配与剖切</a></p>

## AI 如何参与设计与开发

**用熟悉的智能体开发 EDA-Q。** 仓库为 Codex、Claude Code、OpenCode、ZCode、DeepSeek Harness、Kimi Code 等 [12 种客户端](docs/agents/clients.md)整理了接入方式。开发者下载项目后，智能体可按客户端的发现机制或首轮提示读取统一的开发约定，定位源码、修改模块、运行回归并同步教程。客户端适配范围和端到端实测结果分别记录。

**让智能体调用已有的器件库和求解器。** Python 工具接口、JSON CLI 和 MCP 共用参数校验和结果格式。EDA-Q 适配了 Qiskit Metal（Quantum Metal）、KQCircuits、SQDMetal、QFoundry 和 QPDK，可衔接 KLayout 的版图读回与工艺 DRC，并向 Ansys、COMSOL 和 Palace 提交电磁求解任务。我们已跑通 CLI 和 MCP 调用，验证了版图构建、GDSII 与 OASIS 读回和 COMSOL 原生求解。[运行示例](#接入智能体并构建版图)

**让修正经验跨会话复用。** Verifier 根据近期失败调整检查顺序和复核范围。在一次电路测试中，电容误用了电感单位。Verifier 将单位检查提前，并增加了 SI 单位复算。Harness 保存修正和核验依据，另一个会话可以读回并复用。同一修正在两个不同输入上通过后才进入推荐，遇到反例可以撤回。[复现实验](#验证并复用修正经验)

**根据求解反馈调整几何参数。** QSteer 已演示由大模型提出几何参数、EDA-Q 求解并回传物理量，再由模型根据偏差提出下一轮候选的过程。[运行调优示例](#用-qsteer-调整几何参数)

**按工艺版本开展设计评审。** Flip-Chip V1 PDK Skill 将倒装焊工艺要求整理为可复用的检查步骤。智能体可以查阅读出腔方向和参数，复核布线间距、铟柱、焊盘与双片配准，并根据实际版图和验证证据组织加工评审。[使用 PDK Skill](#用-pdk-skill-评审设计)

## 快速开始

[下载 v4.0.0 源码](https://github.com/Q-transmon-xmon/EDA-Q/releases/download/v4.0.0/EDA-Q-v4.0.0-source.zip)或克隆仓库，在项目根目录激活 Python 3.10 以上的虚拟环境。首次使用推荐 Python 3.12。[创建虚拟环境](CONTRIBUTING.md)

```sh
python -m pip install -e ".[desktop]"
python -m edaq.desktop
```

默认打开可编辑的 3 × 3 参考工程。按 **F5** 生成双片版图，点选一个器件查看位置、尺寸和关联对象，按 **F6** 检查掩膜，按 **Ctrl+S** 保存工程。默认参考工艺用于学习和几何验证。工作台右上角可切换语言与明暗主题。

| 想完成的任务 | 安装命令 | 入口 |
| --- | --- | --- |
| 用 Python 设计和计算 | `python -m pip install -e .` | [等效电路示例](examples/18_equivalent_circuit.py) |
| 查看三维层栈和双片装配 | `python -m pip install -e ".[desktop-3d]"` | 桌面按 **4**，需支持 OpenGL |
| 逐步运行设计教程 | `python -m pip install -e ".[notebook,qfoundry]"` | [11 本 Notebook 与可选依赖](tutorials/README.md) |
| 从智能体调用设计工具 | `python -m pip install -e ".[agent]"` | [CLI 与 MCP 配置](docs/agents/README.md) |

## Q36 设计演示

从 6 × 6 拓扑中选取 Q14，计算能谱、搜索磁通偏置、优化读出腔，再对比两档网格的 Palace 场解。随后查看自动布局布线、四项专项 DRC 和双格式掩膜读回。视频采用 XY/Z 共线控制方案，共 138 个网络，与下方内置参考版的布线配置不同。

[![Q36 中文演示，从拓扑设计、工作点调优到双片掩膜导出](docs/images/q36-demo-zh.gif)](https://github.com/Q-transmon-xmon/EDA-Q/releases/download/v4.0.0/EDA-Q-Q36-ZH.mp4)

**[下载中文版视频](https://github.com/Q-transmon-xmon/EDA-Q/releases/download/v4.0.0/EDA-Q-Q36-ZH.mp4)** · [中文字幕](https://github.com/Q-transmon-xmon/EDA-Q/releases/download/v4.0.0/EDA-Q-Q36-ZH.srt) · [English](https://github.com/Q-transmon-xmon/EDA-Q/releases/download/v4.0.0/EDA-Q-Q36-EN.mp4)　 1080p · 1 分 03 秒 · 无声

## 在桌面探索 36 比特倒装芯片

安装桌面依赖后，运行 `python -m edaq.desktop --q36`，或选择 **分析 → Q36 设计评审**。源码和 wheel 均内置 **Flip-Chip V1** 参考包，无需另找工艺目录。

在 6 × 6 阵列中点选 **Q14**，查看与它相连的四个近邻。将跃迁频率设为 **4.55 GHz**，对称双结模型会给出约 **0.16323 Φ₀** 的磁通工作点。切到电磁提取页，可以对比 Palace 的两阶归档结果，或切换四种读出方案，查看每个通道的谐振腔长度、加载频率和耦合强度。

> 参考版包含 36 个量子比特、60 个耦合器、174 个网络和 3,307 对铟柱。调谐只改变模型偏置。导出保留原始掩膜，载片工程初筛仍有 89 个 `BASE_WIDTH` 标记。复查需安装 KLayout 主程序。工程初筛和归档仿真均不能作为加工放行依据。

## 用 Python 从拓扑生成版图

下面的例子生成一个含 6 个节点、5 条边的连通拓扑，按 3 mm 格距放置器件，将拓扑和双格式版图写到用户目录。使用上面的 `desktop` 环境即可运行，无需外部器件库。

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

[完整示例与版图读回](examples/11_topology_design.py) · [自定义拓扑与 OpenQASM](tutorials/01_topology.ipynb) · [自动布局布线](tutorials/05_layout_routing.ipynb) · [GeoSynth](docs/geosynth.md)

## 一套工艺接口，五种器件库

同一张拓扑可以搭配 **QFoundry、Quantum Metal、SQDMetal、KQCircuits、Quantum RF PDK** 的器件。适配器负责解析原生几何和端口，工艺配置提供图层、尺寸与检查规则。各库的安装方式、支持范围和授权条件见[功能与依赖说明](README_v4.md)。[64 比特跨库示例](plugins/flipchip_v1/README.md)展示了如何保持连接关系，分别重建五套版图。

**Flip-Chip V1** 是倒装工艺配置名称，`sc-chip-pdk 0.1` 是配套资源包版本。可直接读取内置快照并记录工艺指纹，或用 `FlipChipV1Provider(path)` 打开单独管理的工艺目录。

```python
from edaq.pdk.flipchip_v1 import bundled_flipchip_v1

with bundled_flipchip_v1() as pdk:
    print(pdk.technology.name, pdk.process_fingerprint)
    print(pdk.qualification()["reference36"]["carrier_screening_markers"])
    variant = pdk.readout_reference("side-filter")
    q14 = next(r for r in variant["electrical"] if r["q"] == "Q14" and r["gap_um"] == 10)
    print(round(q14["loaded_readout_GHz"], 3), "GHz")
```

[工艺手册](plugins/flipchip_v1/handbook.md) · [读出方案与评审报告](plugins/flipchip_v1/README.md) · [PDK 教程](tutorials/06_pdk.ipynb)

## 分析与优化

| 设计问题 | 入口 |
| --- | --- |
| 结能量和电容如何影响跃迁频率、非谐性与相干时间？ | [等效电路与损耗预算](tutorials/02_equivalent_circuit.ipynb) |
| 如何把场解得到的电容矩阵送回电路模型？ | [电磁提取与参数回灌](tutorials/04_electromagnetics.ipynb) |
| 如何给定目标物理量，比较器件参数并分配求解预算？ | [QSteer 联合优化](tutorials/11_joint_optimization.ipynb) |
| 如何从工程输入重建版图并追踪检查结果？ | [完整设计流程](tutorials/07_full_workflow.ipynb) |

工作台中选中器件后按 **F9** 打开研究窗口。Ansys HFSS/Q3D、COMSOL 和 Palace 通过独立适配器调用。实际求解需要相应软件、运行环境和适用许可，具体求解类型与限制见[模块说明](README_v4.md)。

## 接入智能体并构建版图

在仓库根目录启动编码智能体，可以先给它一条明确的开发任务。

> 先读 AGENTS.md，找到网格拓扑生成器，为 2 × 3 网格的连通性补充回归测试，运行相关用例，并说明是否需要同步拓扑教程。

要让智能体直接调用设计工具，在桌面工作台使用的虚拟环境中执行以下命令。

```sh
python -m pip install -e ".[agent,desktop]"
edaq-agent list
edaq-agent call edaq_capabilities
edaq-agent call edaq_project_inspect --input examples/agents/inspect.json
python -m examples.agents.layout
```

[Python 示例](examples/agents/layout.py)为六比特工程的副本添加参考配置，生成版图，分别读取 GDSII 与 OASIS 并核对连通性。每次运行会在 `~/edaq-examples` 下新建目录，打印工程修订标识和连通性标识。检查时既要看接口是否返回 `ok`，也要看物理检查的 `passed`。

接入 MCP 时，使用虚拟环境的 Python 作为本地 stdio 服务命令，参数为 `-m edaq.agent.cli mcp`。在仓库根目录启动服务，让智能体先调用 `edaq_capabilities`，再以 `{"project":"examples/projects/grid_2x3.json"}` 调用 `edaq_project_inspect`。[客户端配置与实测范围](docs/agents/clients.md) · [中文配置指南](docs/agents/README.md)

### 选择器件库与求解后端

能力探测会返回已注册的版图后端、可用模块和已配置的资源路径。智能体可结合任务目标和 PDK 配置，选择 `edaq_layout_build` 的工程配置。工艺提供规则文件时，配置 `EDAQ_KLAYOUT_EXECUTABLE`，并在构建请求中指定 `"run_drc": true`。连通性与工艺 DRC 需要分别核对。

适配器把不同器件库的参数、几何层、端口、材料、封装和工艺规则映射到统一的工程与计算模型。新后端可以通过 [`edaq.project_backends`](edaq/pdk/registry.py) 注册。SQDMetal 通过器件适配器接入，与能力探测列出的独立版图后端分开管理。用户可以保留原有设计环境，在同一工程流程中继续布局、验网、电路计算、电磁仿真和优化。

运行原生静电求解示例前，请[将 `EDAQ_AGENT_WORKSPACE` 指向仓库外可写的新目录](docs/agents/clients.md#test-coverage)，并确认本机 COMSOL 可用。

```sh
python -m pip install -e ".[agent,comsol]"
edaq-agent call edaq_em_solve --input examples/agents/plate_pair_comsol.json
```

当前智能体工具使用 `plate_pair` 双平板模板。复制[输入文件](examples/agents/plate_pair_comsol.json)，将 `backend` 改为 `ansys` 或 `palace`，指定新的 `output`，并安装对应依赖和求解器，即可切换后端。核对结果的单位、请求标识、后端、工程修订和原生证据。任意器件与封装模型参阅 [Python 电磁仿真教程](tutorials/04_electromagnetics.ipynb)。

## 验证并复用修正经验

```sh
edaq-agent call edaq_harness_plan --input examples/agents/harness_lc.json
edaq-agent call edaq_harness_run --input examples/agents/harness_lc.json
```

示例电路的电容为 100 fF，电感为 10 nH，目标频率为 5.0329 GHz。检查 `check_order`、`findings` 和 `run_id`。若验证失败，保持目标与容差不变，在修正输入中用 `retry_of` 关联失败记录。用另一个会话打开同一工作区，再次调用 `edaq_harness_plan`，查看可复用的经验。

[教程 08](tutorials/08_other.ipynb) 展示单位错误、SI 复算和两组输入验证的过程。安装 `.[dev,agent]` 后运行 `python -m pytest -o addopts= -q tests/unit/test_agent_harness.py`，可验证跨会话复用及反例触发的推荐撤回。

## 用 QSteer 调整几何参数

先运行[教程 11](tutorials/11_joint_optimization.ipynb) 中的离线策略回放。要运行大模型调优，请配置 COMSOL 6.3，并将配置好的原版 QSteer 客户端加入 `PYTHONPATH`。把 `MODEL_ID` 替换为实际模型名称，每次选择新的输出目录。

```sh
python -m examples.qsteer_em --output ../edaq-runs/shunt --max-trials 3 --qsteer-model MODEL_ID
```

[调优程序](examples/qsteer_em.py) 改变分流电容的电极宽度，比较两档网格下的结果，再计算跃迁频率与 5 GHz 目标的偏差。各轮记录保存在 `run.json`。省略 `--qsteer-model` 时使用预设候选序列，仍会调用 COMSOL。

## 用 PDK Skill 评审设计

在支持技能发现的客户端中选择 `flipchip-v1-pdk`，其他客户端可以直接读取[技能说明](.agents/skills/flipchip-v1-pdk/SKILL.md)。例如，可以向智能体提出以下任务。

> 使用 Flip-Chip V1，比较 Q14 在 10 µm 片间距下的 axial-direct 和 side-filter 方案。列出读出腔方向、长度、加载频率和耦合强度。根据实际掩膜复核布线间距、铟柱、焊盘和双片配准，给出工艺指纹与各项证据来源。缺少证据的项目标为待核实。

对照[设计手册](plugins/flipchip_v1/handbook.md)和[四版评审报告](plugins/flipchip_v1/README.md)核查结果。电气数据必须对应各自的几何版本。

## 参与开发

欢迎通过 [Issues](https://github.com/Q-transmon-xmon/EDA-Q/issues) 提交可复现的问题。新增器件、工艺或求解后端前，请阅读[贡献指南](CONTRIBUTING.md)和[测试说明](docs/development/testing.md)。个人工程、求解结果与智能体记录保存在源码树外。

## 许可

[旧版发布记录](https://github.com/Q-transmon-xmon/EDA-Q/releases/tag/v3.1.0)与[原项目贡献者](https://github.com/Q-transmon-xmon/EDA-Q/tree/8bbab1a99c75b147a747c5244955057ed418cf0b#key-project-leaders)可在历史版本中查阅。沿用的 Apache-2.0 材料见[原版权说明](COPYRIGHT.md)。

EDA-Q v4 新增自有代码按 [MIT](LICENSE) 许可分发。工艺资料、器件库、模型权重及第三方依赖各自适用其许可。再分发桌面运行时请参阅[桌面发行说明](docs/desktop_distribution.md)。

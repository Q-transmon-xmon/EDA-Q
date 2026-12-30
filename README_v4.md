# EDA-Qv4

EDA-Q 的模块化量子芯片设计工具覆盖拓扑设计、器件选型、摆放、PDK 布线、几何验证以及 GDS/OASIS 导出与读回。已布线的设计可提交至外部电磁求解器。

## 功能模块

Flip-Chip V1 倒装产线接口使用经指纹校验的 sc-chip-pdk 工艺包。五种器件库的 64 比特工程可从同一拓扑流程生成双片掩膜、局部电容矩阵和加工评审交付包。[工艺包与复现命令](plugins/flipchip_v1/README.md)

各模块的完整 API 与使用方法见 [tutorials：模块教程与 Metal 专题](tutorials/README.md)。实现更新须同步教程并通过 `python -B tools/check_tutorials.py --require-execution`。

adaptive 布局与 Metal 完整信号装配默认把封装引脚均分到四边（各边数量差至多 1），按最终载片各边的可用长度等距展开，预留角部与边界空间。`pad_pitch` 是最小节距；真实焊盘按端口法向旋转，并按 PDK 半径和完整 CPW 包络检查扇出。使用 `RoutingPolicy(package_layout="two_sides")` 可选择原两侧策略；`fixed_v1` 保留参考掩膜。操作与真实版图见教程 05、09。

| 模块 | Python 包 | 当前能力 |
| --- | --- | --- |
| 拓扑设计 | `edaq.topology` | 用户自定义、节点/边编辑、JSON、网格/六边形算法、seed 随机/连通连接、OpenQASM 2 交互综合、外部算法注册 |
| 等效电路计算 | `edaq.equivalent_circuit` | LC 网络、完整余弦能谱、多模 transmon 参数查询、分通道损耗预算与相干时间 |
| 器件设计 | `edaq.devices` | PDK 组件模型、原生组件包装、显式端子适配、通过注册后端评估和选择参数候选 |
| 电磁仿真 | `edaq.electromagnetics` | 按布局和 PDK 语义层生成求解模型，支持 COMSOL、Ansys HFSS/Q3D 和 Palace 适配器 |
| 设计优化 | `edaq.optimization` | 单模块与跨模块搜索、QSteer 参数提案、分阶段调用预算、结果复用与断点续跑 |
| 自动布局布线 | `edaq.layout` | 逻辑坐标到米制摆放、器件/耦合/控制/读出装配、scpd 与 GeoSynth 平面路由策略及插件 |
| PDK | `edaq.pdk` | 原生器件目录、层/规则/CPW/来源指纹、项目插件与工艺 DRC 回调 |

统一端子、能力 profile、连接计划与计算交换位于 `edaq.interfaces`。底层 `Design`、参数、几何、端子和物理 `Connectivity` 位于 `edaq.core`。详细依赖、原 EDA-Q 行为对应和后续边界见 [模块架构](docs/architecture/module_boundaries.md)。

## 等效电路计算

单器件脚本可直接构建 `CircuitModel`，调用 `calculate_equivalent_circuit(circuit=model)`。电容和电感使用带单位的 `Quantity`，约瑟夫森结输入为 `EJ/h`，支路磁通偏置使用 Φ₀，偏置电荷使用库珀对数。节点 0 为地，正整数按 `node_names` 的顺序编号。能级 `level.i` 以基态为零，单位 GHz。

基础安装可求线性 LC 网络和单节点完整余弦哈密顿量。多节点非线性能谱和带态标签的查询使用 Python 3.11+ 与 QSuperCircuit 0.1.0，在 EDA-Q 环境中运行 `python -m pip install "<QSuperCircuit 检出目录>"`。本地多模截断可用 `cutoff`、`local_levels` 和 `max_dimension` 指定。对称零偏置 0–π 算例可选 `coordinates="symmetric_zero_pi"` 和 `charge_cutoff`。浮置电路在固定总电荷为零的子空间求解。对电容耦合的接地 transmon，`CircuitQuery.network` 返回带节点标签的频率、非谐性和静态 ZZ，可同时指定驱动端口。查询结果保留态标签、模型筛查与独立参考验收状态。

拓扑流程通过 `CircuitModel.from_topology` 传入各器件的并联电容、结能量和每条边的互电容。导体提取流程通过 `CircuitModel.from_capacitance_result` 读取仿真输出，再按同一节点顺序补入电感与结。参见[独立器件脚本](examples/18_equivalent_circuit.py)和[计算教程](tutorials/02_equivalent_circuit.ipynb)。

将能谱计算结果与一组 `LossChannel` 传给 `calculate_coherence`，可按跃迁求出各通道的衰减率或频率抖动、总 Q、T₁、纯退相干时间和 Ramsey T₂。参与率、材料损耗和标定率由调用者提供。模型假设各通道独立且损耗较弱。准静态 1/f 项使用一阶偏置灵敏度，频带上限应远低于 Ramsey 观测时长的倒数。教程演示按 Ramsey T₂ 对结能量候选排序。[损耗与相干时间教程](tutorials/02_equivalent_circuit.ipynb)

## QSteer 联合优化

`edaq.optimization` 接受带单位和网格的设计变量、目标容差以及一组有依赖关系的评价阶段。单模块任务可只提供一个阶段。联合任务可以先重建布局，再将电磁提取结果送入等效电路。阶段使用现有 `CalculationRequest` 与 `CalculationResult`，可用 `CandidateRejected` 记录几何不可行、模态识别失败或网格未收敛。运行报告按各目标误差与容差之比的最大值选优，全部目标进入容差后停止。

`run_optimization` 可以使用确定性坐标搜索、预设候选或 QSteer 智能体。将原 QSteer 项目根目录加入 `PYTHONPATH` 后，可向 `QSteerStrategy(chat, model=...)` 注入 `experiments.qdo_comparison.common.llm_client.chat`。在线时发送任务中的参数、指标和近期观察记录，由原客户端读取模型配置。本地协议回放和确定性策略可离线执行。可选的 `relations=True` 开启单变量幂律提名和留出检验。

从项目根目录运行以下命令。每个运行使用新目录；`run.json` 保存参数、决策、各阶段调用次数和停止原因，`results/` 保存请求与求解证据。用 `resume_from` 继续同版本任务，或用 `reuse_from` 在改变目标后复用相同物理请求。比较算法成本时应分别使用空缓存。

```powershell
python -m examples.qsteer_readout --layout-only --directory ../edaq-output/readout-layout-run
python -m examples.qsteer_readout --directory ../edaq-output/readout-joint-run
python -m examples.qsteer_em --output ../edaq-output/transmon-comsol-run
python -m examples.qsteer_readout --qsteer-model deepseek-v3.2 --directory ../edaq-output/readout-qsteer-run
```

读出单元沿用 Q36 的局部几何并固定馈线端口，外耦合线宽由两端口集总电路复核。原生 COMSOL 算例独立评估倒装分流电容几何和 transmon 跃迁。使用不同 PDK 或更换模型、求解器版本时应同步修改物理请求和任务版本。[可执行优化教程](tutorials/11_joint_optimization.ipynb)

## 三种量子芯片平台

超导芯片流程位于 EDA-Qv4。上一级 `EDA-Q-new` 目录里的 `EDA-Q-IonTrap.zip` 和 `EDA-Q-Photonic.zip` 各自提供可独立安装的工程入口、工艺配置和几何示例，分别导出 STEP 和 GDS。安装与运行命令见各压缩包内的 README。

## 运行环境

Python 3.10+，QFoundry 流程需要 KLayout、KQCircuits 和本地 QFoundry PDK 源码。

```powershell
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -e '.[dev,notebook,qasm,qfoundry,metal,kqcircuits,qpdk]'
.venv/Scripts/Activate.ps1
```

原生框架需要 KQCircuits 的 `font_polygons.oas`，若安装包未包含，可设置 `EDAQ_KQCIRCUITS_FONT` 指向真实资源。当前工作区的相邻 `KQCircuits` 源目录也会被检测。缺少外部 `kcq` 时，Waveguide/Pin 明确报告不可用；随库 Port/Transmon 使用有来源记录的 headless pin 元数据适配，原 PDK 文件不会被修改。

GDS 默认使用随基础依赖安装的 `gdstk`；需要旧 `gdspy` 后端时安装 `.[legacy-gds]` 并显式选择。NumPy 支持 1.24–2.x，避免 Metal/KQCircuits 环境与旧的 `<2` 约束冲突。源码、输出与本地缓存的组织方式见 [目录规则](docs/architecture/repository_hygiene.md)。

## 拓扑先行

```python
from edaq.topology import custom_topology, generate_topology
from edaq.layout import build_layout, place_topology
from edaq.pdk.providers import QFoundryProvider
from edaq.export import export_compiled

# 方式一：用户自定义。
graph = custom_topology(
    positions={"A": (0, 0), "B": (1, 0)}, edges=[("A", "B")],
)
# 方式二：算法定义；两种方式共享相同的后续流程。
graph = generate_topology("grid", rows=2, columns=3, edges="full")

topology = graph.select_models(qubit="qfoundry.squid", coupler="squid_bridge")
placement = place_topology(graph, pitch=3e-3)
design = build_layout(topology, placement, pdk=QFoundryProvider())
export_compiled(design, "../edaq-output/my_layout")
```

`TopologyGraph` 只描述节点、边及无量纲逻辑位置；`TopologySpec` 绑定器件/耦合器型号和参数。`placement` 是独立的米制坐标。实际端子和网络通过 `design.connectivity` 访问。旧 `compile_circuit`、`CircuitSpec` 和 `design.topology` 仅保留兼容桥；新代码使用上述 API。安装 `edaq[qasm]` 后可调用 `generate_topology("qasm", path="chip.qasm", seed=11)`。它按双比特交互频次搜索格点并生成近邻边。只提供节点与边时，`place_topology` 会尝试推导格点。非网格连接需要指定逻辑坐标并使用适合的路由策略。旧算法仍可通过 callback 接入。

## 使用版本化项目

[2×3 项目](examples/projects/grid_2x3.json) 使用一份逻辑拓扑和四套 PDK profile。QFoundry 选用固定浮置桥与四边封装。Metal 选用混合原生比特、交指电容和跨片读出原型。KQCircuits 根据相邻边和可用端子分配 Swissmon 端口与朝向，支持手动锁定指定端口。内置 QPDK 后端使用原生 Xmon 和双端开路 CPW，并开放完整的器件目录、原生导出与工艺资源。使用方法见 [QPDK 接入](plugins/quantum_rf/README.md) 和 [布局布线 Notebook](tutorials/05_layout_routing.ipynb)。外部后端可通过 `edaq.project_backends` 注册。

```powershell
python -m pip install -e '.[qfoundry,metal,kqcircuits]'
edaq-project build examples/projects/grid_2x3.json --profile qfoundry --output ../edaq-output/projects/grid_2x3/qfoundry
edaq-project verify ../edaq-output/projects/grid_2x3/qfoundry --format oas
```

`--profile` 可换为 `metal`、`kqcircuits` 或安装 `edaq[qpdk]` 后使用 `qpdk`。每套 profile 使用独立输出目录。`positions` 是无量纲逻辑坐标，`pitch_m` 和裸片尺寸以米为单位，器件参数遵循所选 PDK 的原生接口。PDK 路径由命令行或各适配器的环境变量提供。`project-report.json` 记录项目和 PDK 内容指纹，可将报告中的 `pdk_revision` 放入对应 profile 以锁定该版本。

`verify` 只读取选择的 GDS/OASIS 和 `connectivity-check.json`，逐片提取指定层的直流导体，比较预期端点并报告缺端、开路、短路和接地错误。验证覆盖声明的端点和导体层。电容与场耦合数值、跨片凸点、工艺 DRC、EM 和制造资格有各自的验证口径。

### 锁定项目与复现导出

```powershell
edaq-project build ../edaq-output/projects/grid_2x3/qfoundry/project.lock.json --profile qfoundry --output ../edaq-output/projects/grid_2x3/rebuilt --reference ../edaq-output/projects/grid_2x3/qfoundry/project-report.json
```

`project.lock.json` 锁定选用 PDK 的内容。报告保存物理网络和整数网格掩膜指纹，可比较不同环境的 GDS 与 OASIS。Python 和 Notebook 通过 `LayoutProject.load`、`save`、`make_design` 和 `build_layout_project` 使用同一份输入。项目生成的 Design 支持 JSON 配方保存和加载。使用 `project.with_profile_overlay(profile, changes)` 可派生工程并递归覆盖选型或参数，保留 PDK 指纹。随后重新构建并保存。

KQCircuits profile 的 `route_constraints` 支持固定路径、途经点、米制目标长度、公差及非轴向直连。还可配置 `keepouts`、`matched_groups` 与明确的 `terminations`。成组路由保留既有走线，冲突时有限重排并在失败时回滚本组。查看 `routing-report.json` 与 KLayout 的 `routing.lyrdb` 可定位失败网络和端口。

独立验网清单 v2 支持多个导体平面和明确的过孔或凸点接触。指定 `--drc-executable` 会调用原版 QFoundry KLayout deck，生成每片的 `.lyrdb` 和规则统计。报告的 `connectivity_passed` 和 `drc_status` 分别记录连通性和工艺结果。请求 DRC 后，只要有违规或后端执行出错，构建就返回失败并保留已导出的版图与报告。内置工程缺失 EBL 写场时会报出相应违规。

拓扑生成与放置可从 [拓扑教程](tutorials/01_topology.ipynb) 开始，四套工艺的同一工程示例见 [布局教程](tutorials/05_layout_routing.ipynb)。

## 完整 QFoundry 目录

```python
from edaq.pdk.providers import QFoundryProvider
from edaq.devices.pdk_component import native_component_library

pdk = QFoundryProvider()
catalog = pdk.catalog
print(catalog.parameters("qfoundry.qubits.TransmonStar"))
cell = catalog.create("qfoundry.qubits.TransmonStar")
cell.write("transmon_star.gds")
library = native_component_library(pdk)
```

当前参考目录含 18 个随库元素/静态 top 和 2 个外部 kcq 元素；技术资源有完整 SHA256 清单。原生组件进入 v4 后保留真实层和 `native_pin`。自动布线需要显式图层/终端绑定以及相应耦合、路由和验证适配。目录覆盖、几何生成、自动连接和制造验收各有独立证据。原始 `AlignementMarks.TOP` 是空 top，报告保留这一事实。

## Qiskit / Quantum Metal 器件来源

`edaq.pdk.metal` 新增原生 Metal 目录与缺省技术包；`MetalComponent` 保留真实几何、引脚和仿真结语义。
本地 Quantum Metal 0.9.0 的 48 项目录（包含 user_components）已完成原生生成、v4 导入及 GDS/OAS 读回。`MetalLayout` 提供共享会话、PDK 截面、器件替换与端口对齐、尺寸驱动放置和自动避障布线；见 [Metal 专题教程](tutorials/09_metal.ipynb)。几何通过不代表数值耦合标定或工艺认证。

```powershell
python -m pip install -e '.[metal]'
python examples/13_metal_library.py
python tools/verify_metal_catalog.py
python examples/14_metal_topology_layout.py
python examples/15_metal_full_layout.py
```

两份 Metal 脚本默认生成 2×2 阵列，分别演示混合器件互连和含封装引脚的完整信号装配。通过 `--rows`、`--columns` 设置规模。原生器件替换和端口对齐见 [Metal 兼容方案](docs/architecture/qiskit_metal_compatibility.md)。

## KQCircuits 器件来源与版图组合

`edaq.pdk.kqcircuits` 接入 KQCircuits 原生 PCell、参数 schema、face/layer、refpoint、静态版图资源和 v4 组件模型。当前本地源码目录发现 80 个 PCell；全目录默认构建审计区分普通生成器件、refpoint-only 的 `NoSquid` 与 `Qubit`/`TestStructure` 抽象基类。
`KQLayout` 使用拓扑选型与实际端口完成 PDK 驱动的单层 CPW 自动布线，支持明确的场耦合意图和 v4 计算快照；Swissmon `cplr2/cplr0` 组合示例见 [KQCircuits 专题教程](tutorials/10_kqcircuits.ipynb)。GDS/OAS 导出按 face/layer 语义映射到 Technology，并逐层读回。
缺省 CPW/图层只供工程示例使用，工艺状态保持 `unqualified_defaults`；多 face 过孔/转换、内部器件参数到等效电路的映射、EM 和制造资格需后续适配。完整源资源建议设置 `EDAQ_KQC_SOURCE` 指向 KQCircuits checkout。架构边界见 [KQCircuits 兼容说明](docs/architecture/kqcircuits_compatibility.md)。

在同一 Metal 运行时还可使用 `SQDMetalProvider`，通过 `MetalLayout` 生成和导出 SQDMetal 器件。当前原生验证覆盖 Xmon。参见 [SQDMetal 适配说明](docs/architecture/sqdmetal_compatibility.md)。

## 验证

快速单元回归使用 `python tools/check_project.py --quick`；环境、可选依赖和完整验证范围见 [开发验证说明](docs/development/testing.md)。

```powershell
python tools/check_project.py --execute-tutorials
python tools/verify_qfoundry_catalog.py
```

36 比特全可调双片的加工评审实例从 6×6 拓扑生成两张单片掩膜、倒装叠合图和独立测试片，并在导出文件上运行两套 QFoundry 规则。运行方式和工艺假设见[加工评审实例](examples/q36_tunable/README.md)。早期冻结版的掩膜和连通性复现命令见[回归说明](docs/architecture/component_interface_design.md)。

当前装配覆盖有序平面阵列和 KQCircuits 受约束的非轴向布线。拥挤、间距不足或越界会拒绝导出。任意拓扑全局放置及跨层自动选路仍待扩展。当前产物用于工程几何审查，`fabrication_released=false`。

## 电磁仿真

`simulate_electromagnetics(design, study=study, service=service, backend="comsol")` 接受独立器件脚本创建的 `Design`，也接受由拓扑生成并完成布局布线的整片设计。`EMStudy` 定义研究和网格，`EMPort` 定义信号到参考导体的积分方向。`sweep_electromagnetics` 为每个设计和研究保留独立版本与原生工程。[双芯片平板脚本](examples/17_multichip_capacitor.py) · [电磁仿真教程](tutorials/04_electromagnetics.ipynb)

| 后端 | 研究与输出 | 环境 |
| --- | --- | --- |
| COMSOL | Maxwell 电容、闭合平面回路磁静态电感与磁通、本征模及结 EPR、离散频率多端口 S/Z/Y、MPH 工程 | `edaq[comsol]` 和具备 RF、AC/DC 模块的 COMSOL |
| Ansys | HFSS 本征模、结 EPR 及多端口 S/Z/Y。Q3D Maxwell 电容与 AC/DC 电阻、电感矩阵。保留 AEDT 工程、Touchstone 和收敛记录 | `edaq[ansys]` 和 AEDT。2022 R1 在 Windows 上使用 `edaq[ansys-2022]` 及 `AnsysBackend(..., version="2022.1", non_graphical=False)` |
| Palace | 本征模、离散频率多端口 S/Z/Y、Maxwell 电容、磁静态电感、磁通和集总电感 EPR。支持双缝 CPW、芯片侧壁波端口、局部与自适应细化，保留 Gmsh、JSON、原生表格和可选场数据 | `edaq[palace]`，运行时通过 `PalaceBackend(command=...)` 指向支持 v0.20 输入格式的 Palace 可执行文件或启动命令 |

由布局端子创建集总端口时可使用 `EMPort.from_terminals`。Palace 的 `EMPort.from_cpw` 可从布线端子的宽度、间隙和方向构造双缝端口。Q3D 的 `EMRLPath` 指定同一导体的两个侧壁终端，AC 提取频率由 `target_hz` 指定。Palace 磁静态需要连续金属回路，`EMFluxSurface` 输出 1 A 参考激励下沿 +Z 的磁通。`quantize_josephson` 接收已求解的本征模和 Josephson 结端口名称，返回一阶四次近似下的频率、非谐性和交叉 Kerr。

HFSS 和 Palace 支持侧壁波端口。双缝 CPW 驱动支持 HFSS、COMSOL 和 Palace。统一结果在参考阻抗为正实数时从 S 推导 Z/Y。

HFSS 的动能电感本征求解针对单个孤立模，自洽更新薄膜电抗，并将原生表面电流的储能计入 EPR。COMSOL 磁静态的激励需要一个连续平面回路和独立孔口。Palace 静磁动能电感使用 v0.20 的 `Superconductor` 边界。Q3D 的交流、直流 RL 针对具有体电导率的常导金属。跨后端对照可以使用 [器件库验证脚本](tools/verify_em_libraries.py)，每次运行会在求解工程旁保存带单位的电容矩阵。

`EMStack` 接受介质体、各芯片的物理金属层、线键合及空气桥。芯片掩膜使用局部米制坐标，每层提供 `origin_m` 和 `z_m`。端口、接地点和封装互连使用组装坐标。上下电极在 XY 投影重合时可用 XYZ 坐标指定接地点。常规薄膜使用电导率和厚度，超导薄膜可传每方动能电感，也可由工艺证据的 London 穿透深度及膜厚换算。

`make_em_request(design, study, evidence=process)` 将同一份工艺证据用于任一后端。也可在 PDK 提供器实现 `process_evidence(design)`。QPDK 单芯片 M1 从原生工艺读取膜层高度、硅介电常数与损耗，采用原生理想导体模型。涉及其他层、跨片贴合或实测薄膜参数时传入该装配的 `ProcessEvidence`。在其他器件库中，使用对应的工艺材料、语义掩膜、介质尺寸及层高即可复用同一个求解接口。

`qualify_em(design, study=study, evidence=process, mesh_policy=policy, service=service, backend="comsol")` 根据工艺证据创建物理模型。通过 `convergence.outputs` 选择考核量，逐档缩小网格并保存原生工程路径、请求版本和相邻解的相对变化。达到容差时返回 `mesh_converged`。工艺、制造放行和实物测量仍分别记录。

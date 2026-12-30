# EDA-Qv4 功能模块与公共契约

新增器件来源见 [Qiskit / Quantum Metal 兼容方案](qiskit_metal_compatibility.md)：
46 项原生目录、v4 包装和缺省技术包已接入，受限 36 节点阵列验证通过。
Metal CPW 引脚保留 electrical 语义；完整控制/封装、可调耦合器和工艺资格分别验收。

本轮将拓扑设计、等效电路计算、器件设计、电磁仿真、自动布局布线、PDK 拆为实际的 Python 包。
Q36 是布局模块的回归实例。各模块通过显式数据与能力接口连接，避免把器件继承关系或某一张版图的坐标当成通用接口。

## 基础模块及实施状态

| 模块 | 目录与入口 | 输入 → 输出 | 当前状态 |
| --- | --- | --- | --- |
| 拓扑设计 | `edaq.topology`；`custom_topology`、`generate_topology` | 用户节点/边或算法参数 → `TopologyGraph`；选型 → `TopologySpec` | 支持自定义编辑、JSON、网格/六边形、随机/连通边与算法注册；原 OpenQASM 2 可用内置格点遗传搜索 |
| 等效电路计算 | `edaq.equivalent_circuit`；`calculate_equivalent_circuit` | 选型后的拓扑、物理输入、计算后端 → 带单位结果 | 支持独立物理网表、Maxwell 电容矩阵和拓扑映射，按需调用 QSuperCircuit 多模引擎 |
| 器件设计 | `edaq.devices`；`ComponentLibrary`、`DeviceDesignService` | PDK 型号、参数、功能目标 → 器件几何或经后端评估的候选参数 | 注册、选型、参数校验、原生 PDK 包装可用；候选评估/优化必须配置真实计算后端 |
| 电磁仿真 | `edaq.electromagnetics`；`simulate_electromagnetics` | 当前几何、芯片材料与物理输入 → 仿真结果及证据 | 支持 COMSOL、Ansys HFSS/Q3D 和 Palace 适配器，并保留收敛/工艺证据 |
| 自动布局布线 | `edaq.layout`；`place_topology`、`build_layout` | 拓扑选型、米制摆放、组件库、PDK、路由/封装策略 → `Design` | scpd 兼容的有序平面阵列与显式插件；尚无通用全局布局、拥塞绕障和多层 via 路由 |
| PDK | `edaq.pdk`；`QFoundryProvider`、`QFoundryCatalog` | 原始器件/工艺资源 → 参数化原语、完整目录、规则/层/来源 | QFoundry 全部随库元素进入目录并可生成；外部 kcq 元素单独声明；另有独立解析测试工艺 |

## 单模块与联合优化

`edaq.optimization` 负责候选设计的提案、评价顺序、预算与恢复。布局构造、电磁提取和等效电路计算各自由所属模块执行。优化任务既可以从单个器件脚本启动，也可以使用整片设计流程生成的布局。

| 扩展场景 | 接入位置 |
| --- | --- |
| 改进某个基础算法 | 在对应领域模块实现算法，通过一个 `Stage` 准备物理请求并调用现有后端。可单独设定该阶段的变量与目标。 |
| 联合优化多个模块 | 在同一个 `OptimizationProblem` 中声明共享变量、各阶段消费的变量和上游依赖。例如先用两档网格提取电容，检查收敛，再将细网格电容交给能谱计算。 |
| 增加搜索策略 | 实现 `strategy(problem, history)`，返回参数更新和决策记录。QSteer、坐标搜索与确定性候选序列共用相同的物理评价入口。 |

物理请求记录模型、工艺和求解设置。固定输入、后端版本或验证准则发生变化时，更新任务版本以隔离缓存。调整目标和容差可以在新搜索中复用相同的物理请求。[可执行教程](../../tutorials/11_joint_optimization.ipynb)

## 依赖与数据流

```mermaid
flowchart LR
    U[用户自定义] --> T[TopologyGraph]
    A[注册的拓扑算法] --> T
    T --> S[TopologySpec: 型号和参数]
    T --> P[显式摆放策略]
    S --> E[等效电路请求]
    E --> D[器件功能设计]
    K[PDK: 器件/规则/层/来源] --> D
    K --> L[布局布线]
    S --> L
    P --> L
    D --> L
    L --> G[Design: 几何和 Connectivity]
    G --> M[电磁仿真请求]
    M --> D
    G --> V[当前几何验证与掩膜导出]
```

箭头表示显式输入或结果传递。等效电路可独立运行，也可读取电磁后端返回的命名导体电容矩阵。
拓扑包不依赖 PDK、KLayout、GUI 或原项目 Qiskit 优化器；布局消费拓扑，拓扑不反向调用布局。
`TopologyGraph.positions` 是无量纲逻辑坐标。`place_topology(..., pitch=...)` 才转换为米制位置。
不能把原 EDA-Q 的 `(0, 1)` 逻辑坐标直接作为米传给布局。

## 命名与迁移

- 逻辑设计统一为 `topology`：`TopologyGraph`、`TopologySpec`、`DeviceSpec`、`CouplingSpec`。
- 布局入口为 `edaq.layout.build_layout(topology, placement, ...)`。
- 实际端子、同片导电网络、电容关系和跨片场关系保存在 `design.connectivity`。
- `design.topology` 仅是旧物理网络 API 的兼容别名；新代码使用 `connectivity`。
- `edaq.compiler.compile_circuit` 与 `edaq.core.circuit.CircuitSpec` 仅保留兼容桥。旧函数给出弃用提示，不承担独立实现。
- `build_qf36()` 保留冻结 TQTC 回归；新实例用 `build_qf36_variant()` 或 `build_layout()`。

## 拓扑的两种来源

```python
from edaq.topology import custom_topology, generate_topology

# 用户自定义：逻辑坐标、节点和边都可以编辑；编辑返回新对象。
graph = custom_topology(
    positions={"A": (0, 0), "B": (1, 0), "C": (0, 1), "D": (1, 1)},
    edges=[("A", "B"), ("A", "C")],
)
graph = graph.add_edges([("C", "D")])
graph.save("topology.json")

# 算法定义：与用户自定义产生同一种数据，不绕过后续检查。
graph = generate_topology("grid", rows=6, columns=6, edges="full")
topology = graph.select_models(qubit="qfoundry.fixed_qubit", coupler="floating_bridge")
```

与原 `EDA-Q/api/topology.py`、`func_modules/topo/primitives.py`、`sub_tag/topology.py` 对齐的行为：

| 原有能力 | v4 接口与范围 |
| --- | --- |
| 指定坐标/连接边；增加删除节点、边 | `custom_topology`；`add_node/remove_node/add_edges/remove_edge` |
| 按行/列批量连接 | `add_grid_edges(rows=..., columns=...)`；连接逻辑最近邻 |
| 阵列、全部/空/随机连接 | `generate_topology("grid", ...)`；精确节点数量、确定性 seed |
| 保持连通的随机拓扑 | `edges="connected", edge_count=...`；生成树后补边 |
| 六边形阵列 | `generate_topology("hex", cells=1..7)`；逻辑拓扑可用，默认轴向耦合器/路由尚不支持任意角度 |
| 原 `positions/edges` 数据 | `from_edaq_options(options)`；保留逻辑单位 |
| OpenQASM 2 与外部算法 | `generate_topology("qasm", path=...)` 合成近邻图。原算法可通过 `TopologyAlgorithms.register(name, original_edaq_algorithm(callback))` 接入 |

## 统一接口与计算交换

`edaq.interfaces` 集中提供两类契约，底层几何与参数仍属于 `edaq.core`。

1. `Terminal` 描述真实位置、朝向、芯片、导体节点、接口机理、角色、能力、容量及未用策略。
   `interfaces.connections` 联合分配耦合端子，检查接口、方向和容量；组件工厂负责几何与终端实现。
   Python 继承 `Qubit` 或存在一个同名 pin 都不足以保证可以连接。
2. `Quantity`、`AnalysisContext`、`CalculationRequest/Result`、`CalculationBackend/Service`
   统一计算单位、operation、schema 版本、请求身份、PDK 来源和设计版本。
   后端结果必须与请求及版本匹配，并返回带单位输出和后端名称；后端还负责其 operation 的输入维度和物理模型有效性。

请求的 `model` 携带实际拓扑或当前物理快照：器件、芯片、网络和米制 WKB 几何都可供后端读取，
并参与请求身份计算。上下文中的 revision 用于识别版本，不替代求解器需要的输入数据。

`AnalysisContext.for_layout` 的版本包括当前几何、器件参数、端子、网络、摆放、芯片尺寸/材料/厚度、变量及 PDK 来源。
这些内容改变后，旧计算结果不再匹配新请求。`QFoundryProvider` 在创建时对全部源文件及工艺资源做来源快照；
更换原生 PDK 源目录或修改源文件后，应使用新的 Python 进程创建 provider；原生 Python 模块不支持热切换。
同一进程的原生模块只允许选定一个 QFoundry 源目录，避免混用不同版本。

`DeviceDesignService.evaluate()` 可发起耦合等特性计算，`optimize()` 从显式候选参数中按带单位目标选优。
计算后端可适配等效电路或 EM；未注册时抛出 `BackendUnavailable`，没有默认估计值。
优化结果不会静默修改布局：采用候选后需要重新生成、验证，仿真结果也需要重新匹配版本。
测试中的 evaluator 是契约夹具，不代表真实耦合模型。

## PDK 的完整性与物理兼容

`QFoundryCatalog` 扫描 chips/elements/junctions/qubits/开发目录 PCell、fixed_cells、静态 GDS/OAS top cell，
并纳入技术文件、层表、DRC/xsection、波导和宏等资源的 SHA256 清单。
当前参考快照包含 **18 个随库元素/静态 top 与 2 个外部 kcq 元素**。
18 个随库项均经过生成和 GDS/OAS 多边形区域读回；`AlignementMarks.TOP` 在原文件中就是空 top，报告单独标记。
外部 `Waveguide`、`Pin` 在当前缺少 kcq 的环境明确报告依赖不可用。

`native_component_library(provider)` 把随库目录注册为 v4 `ComponentModel`；`PDKComponent` 将原生几何写入标准几何表。
默认保留 `pdk_<layer>_<datatype>` 及 `native_pin`，不推测图层极性或 pin 的 drive/flux/coupling 语义。
`layer_bindings` 和 `terminal_bindings` 显式指定映射；错误名称会拒绝。
可以传入已有 library 合并目录。自动布线前还必须补齐该器件的功能端子、耦合器工厂、路由和验证适配。
完整目录覆盖不等于 18 种元素已经全部通过 Q36 互换验证。

兼容处理均在桥接层记录：缺少 kcq 时只适配其 pin 元数据调用；保留旧框架的已移除布尔选项默认值；
KQCircuits 字体使用本地真实资源并记录哈希。原始 PDK 源文件不被修改。
原生导出为平坦的物理层多边形和文字；带孔形状使用整数顶点约束三角剖分，读回与源区域比较。

## 回归与后续实施顺序

现有 Q36 几何、耦合端闭合/间隙、全部信号对、间距、投影、结/补丁接触、封装与实际导出读回继续作为布局验收。
固定耦合 Q36 可用 `tools/verify_fixed_variant.py` 与 scpd 的八组物理掩膜比较。`tools/verify_module_refactor.py` 接受独立保存的版图基线，对固定和可调两款实例逐层比较 GDS/OASIS。
`tools/verify_qfoundry_catalog.py` 将目录核验结果写入 `<外部状态目录>/artifacts/qfoundry_catalog/`。源码和示例回归见 [开发验证](../development/testing.md)，工程重建与导出回读见 [Q36 项目入口](../../README_v4.md#q36-工程重建与交付验证)。

后续按真实后端逐步补足：器件特性/耦合标定、EM 几何/材料/边界/网格接口，
再扩展路由策略和制造验证插件。每个插件都应通过能力声明、输入契约与独立结果验收进入流程。
当前几何审查不包含真实电路/EM 求解与 foundry signoff，产物保持 `fabrication_released=false`。

下一批模块的验收应分别落实：

- 等效电路使用 `CircuitModel` 明确节点顺序、C/L/J 支路和单位。增加可支持的坐标表示时，用独立基准核对低能谱和跃迁。
- 器件功能：将 PDK 参数范围、实际评估模型及适用条件纳入后端，
  先核对单器件和两器件耦合，再让优化器调用；任何采用的新参数都重新生成并验证几何。
- 电磁仿真：明确金属/介质、厚度、边界、端口参考面、网格与收敛证据，
  由求解器插件翻译快照并返回与请求一致的结果，不直接修改布局。
- 布局布线：用新增器件和拥挤布局扩展路由约束回归。工程构建输出独立验网结果。指定 `--drc-executable` 时，QFoundry 工程也会输出 DRC 结果。

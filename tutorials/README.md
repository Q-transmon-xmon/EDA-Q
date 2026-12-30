# EDA-Qv4 模块教程

每本 Notebook 都包含顺序可运行的主示例，以及源码可见的完整 API 参考：签名、字段、用途、调用片段和实现位置。可以在 VS Code 中直接阅读和逐单元执行。

| Notebook | 内容 |
| --- | --- |
| [01 拓扑设计](01_topology.ipynb) | OpenQASM 2 导入、用户自定义、节点/边编辑、JSON、网格/六边形/随机连通拓扑、算法插件、器件选型 |
| [02 等效电路计算](02_equivalent_circuit.ipynb) | 物理网表、LC/transmon/fluxonium、拓扑映射、EM Maxwell 电容回灌、多比特谱与跃迁、截断复算、浮置与 0–π 电路、分通道损耗及 Ramsey T₂ 选优 |
| [03 器件设计](03_devices.ipynb) | 组件库和继承、原生组件包装、端口适配、器件候选评估、基于等效电路的结能量选优 |
| [04 电磁仿真](04_electromagnetics.ipynb) | 单器件与 CPW 端口、双芯片电容回灌、线键合与空气桥、动能电感、磁静态、跨后端 EPR、工艺证据与网格收敛 |
| [05 自动布局布线](05_layout_routing.ipynb) | 拓扑放置、路由插件、按边长等距展开的四边封装、完整 CPW 包络检查、同一拓扑切换四套 PDK、GDS/OASIS 直流验网、Metal 完整信号装配和封装接地 |
| [06 PDK](06_pdk.ipynb) | 技术规则、图层、CPW、PDK 插件注册、SQDMetal 与 Quantum RF PDK 原生目录、QPDK 本地 DRC、Flip-Chip V1 倒装工艺卡与 36 比特载板初筛 |
| [07 全流程](07_full_workflow.ipynb) | 拓扑和示例物理参数到能谱、选型、布局布线、读回与 EM 输入，项目锁定与重建 |
| [08 其他与公共接口](08_other.ipynb) | 桌面工作台、Q36 设计评审、三维装配、Design、参数、端子、物理连接、计算契约、几何工具、渲染器与兼容入口 |
| [09 Metal 专题](09_metal.ipynb) | 全器件原生生成、共享依赖、器件替换/端口对齐、PDK 驱动放置、异构组合自动布线、四边旋转焊盘、场耦合计算交换、端接与读回 |
| [10 KQCircuits 专题](10_kqcircuits.ipynb) | 全 PCell 默认构建审计、端口/refpoint、Swissmon topology 组合、原生 CPW 自动布线、场耦合意图、PDK 层映射与读回 |
| [11 QSteer 联合优化](11_joint_optimization.ipynb) | 单模块与多阶段任务、参数与工艺网格、等效电路反馈、QSteer 策略、确定性基线、求解预算与续跑 |

## 运行

在项目根目录安装，并在 VS Code 的 Notebook 内核菜单选择同一解释器：

```powershell
python -m pip install -e ".[notebook,qfoundry]"
python -m ipykernel install --user --name edaq-v4 --display-name "Python (EDA-Qv4)"
# Metal 示例可另安装：
python -m pip install -e ".[metal]"
# KQCircuits 示例可另安装；完整器件资源建议指向源码 checkout：
python -m pip install -e ".[kqcircuits]"
$env:EDAQ_KQC_SOURCE = "C:/work/EDA/KQCircuits"
# QFoundry 原生示例需要真实源库：
$env:EDAQ_QFOUNDRY_PDK = "C:/work/scpd/PDK_QFoundry-main"
# OpenQASM 2 导入：
python -m pip install -e ".[qasm]"
# 多模能谱与带态标签查询（本地源码路径按安装位置调整）：
python -m pip install "../QSuperCircuit"
# QPDK 目录、布线与本地 DRC：
python -m pip install -e ".[qpdk]"
$env:EDAQ_QPDK_SOURCE = "C:/work/EDA/quantum-rf-pdk"
$env:EDAQ_KLAYOUT_EXECUTABLE = "C:/Program Files/KLayout/klayout_app.exe"
# 教程 06 默认打开内置 Flip-Chip V1。仅在需要指定外部快照时设置下方变量。
# $env:EDAQ_FLIPCHIP_V1_PDK = "C:/work/scpd/sc-chip-pdk"
# SQDMetal 复用 Metal 运行时：
$env:EDAQ_SQDMETAL_SOURCE = "C:/work/EDA/SQDMetal"
```

使用同一个 Python 3.12 虚拟环境安装依赖和运行教程。首个单元会打印实际 Python 路径。运行目录可以是项目根目录或 `tutorials/`，输出默认写入 `~/.edaq/workspaces/<项目标识>/tutorials/<module>/`；可通过 `EDAQ_TUTORIAL_OUTPUT` 指定其他位置。

```powershell
python -B tools/run_tutorials.py
python -B tools/run_tutorials.py --group topology --group pdk
python -B tools/check_tutorials.py --require-execution
```

批量执行器使用启动它的解释器，成功或失败的副本均写入教程输出目录下的 `executed/`。交互执行请使用副本。源码不得保存输出、执行次数或运行时间戳。

默认执行小规模实例。全 QFoundry 目录导出由 PDK 教程的开关启用。外部电磁求解通过教程 04 说明的环境变量启用。未启用的外部求解和缺少的可选源库会显示 `SKIPPED`，并写入该模块的 `execution.json`。

只验证单器件时，从教程 02 的物理网表开始。整片设计从教程 07 的拓扑开始，由器件和边的已知物理参数建立电路，再生成布局。需要从版图提取电容时，使用教程 04 的外部求解器并将带导体顺序的 Maxwell 矩阵传给教程 02 的网表入口。LC、单 transmon 和 fluxonium 在基础环境中可运行。多节点非线性能谱与带态标签查询需要本地安装的 QSuperCircuit。含示例或通用工艺参数的数值结果按教程注明的算例条件解读。

## 电磁示例的验证范围

教程 04 用 COMSOL 求解双芯片电容，按相邻两档网格的电容相对变化检查 1% 容差。线键合和空气桥使用另一组同片双焊盘，分别检查跨接后导体节点的数量。Palace 的跨芯片封装试算曾在 Gmsh 生成体网格时报告表面重叠，该几何的跨芯片互连仍待验证。

同一双焊盘和 8 nH 结端口在本次运行中得到的结参与率为 0.979–0.984，本征频率分别为 COMSOL 11.119 GHz、HFSS 11.343 GHz、Palace 10.198 GHz。需要把这些频率用作精度基准时，应逐后端做网格收敛并核对模场对应关系。教程中的网格收敛记录针对双芯片静电算例。

## API 范围与覆盖

`api_manifest.json` 通过 AST 盘点 `edaq/` 中源码定义的公开类、函数、方法和属性；构造参数和 dataclass/Param 字段归入类条目，继承方法不重复计数。包重导出仍指向定义位置，不重复登记；第三方库和下划线实现不作为产品 API。主示例之外的低层公开接口也纳入参考。冻结 Q36 API 归全流程，公共契约及工具归“其他”。

`api_usage.json` 为每一条 API 保存调用片段和用途说明。参考片段沿用本 Notebook 已建立的变量，各自独立使用；生命周期钩子展示由 Design 安全调用的方法，Protocol/抽象类展示具体实现，重型/外部接口注明前置条件。**参考覆盖与实际执行覆盖分别记录**：主代码单元由执行器验证，参考区不是声称全部片段均已执行。

## 随实现同步

1. 修改实现时，同时更新所属 Notebook 的主示例和 `api_usage.json`；新增 API 必须补用途和调用方法，删除 API 必须移除条目。
2. 运行 `python -B tools/check_tutorials.py --refresh`，刷新源码清单和每本末尾的完整参考区，并审阅差异。
3. 运行 `python -B tools/run_tutorials.py`，保留输出与当前源码绑定的运行证据。当前为保守依赖策略：任意产品源码变化都会使全部教程过期；仅修改某本教程/该组用法时只需重跑该组，共享辅助变化需重跑全部。
4. 运行 `python -B tools/check_tutorials.py --require-execution`。新增/删除 API、实现/签名变化、参考未同步、运行过期、漏执行单元和错误输出都会失败。

默认命令和 pre-commit 只检查源码和参考清单，无需个人运行记录。外部源库需在具备真实依赖的环境验证。`--structure-only` 仅用于编辑过程，不能代替提交前的完整检查；`--refresh` 不会伪造成功运行记录。

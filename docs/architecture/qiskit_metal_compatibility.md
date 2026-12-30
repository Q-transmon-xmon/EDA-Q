# Qiskit / Quantum Metal 与 EDA-Qv4 的兼容方案

## 结论与本轮范围

Metal 可以作为 EDA-Qv4 的第二个原生器件来源。接入应分成**组件来源库、功能接口适配、工艺技术包**三个部分：
Metal 提供参数化几何与 pin，v4 管理 topology、选型、摆放、连接计划和验证，具体制造规则由 Technology/工艺适配提供。
`MetalProvider` 是组件来源与缺省技术包的便利封装；缺少工艺资料不会阻止器件研究与几何验证。

本轮已实现目录、真实 headless 运行、SI 几何/pin 适配、v4 器件注册、原生共享设计导入、原始几何导出和阵列连接原型。
**尚未把 Metal 全目录变成默认 scpd 布线策略可随意互换的器件。**
默认 `build_layout` 的岛边电容端口与跨片控制/读出规则继续存在，Metal electrical pin 不会被重新标记为这些接口来绕过检查。

本地依据为 `C:/work/EDA/qiskit-metal`，发行名 **quantum-metal 0.9.0**，导入名仍为 `qiskit_metal`，
Git revision `911b3e835a8fd4a4348a098f4b58f6b982363895`。接入没有修改该源码。
目录清单记录 Python 源码及项目配置 SHA256；版本变化后应重新跑目录审计和接口验收。

## Metal 如何设计组件

### 参数、继承与重建

`QComponent` 的 `default_options` 按 MRO 深度合并，实例 options 再覆盖；字符串可引用 `QDesign.variables`，并由单位解析器转换。
`make()` 向共享 `QDesign.qgeometry` 写入几何，`rebuild()` 清理旧几何和 pins 后重新生成。
`BaseQubit.connection_pads` 是动态命名的连接器字典，子类的 `_default_connection_pads` 决定每个连接器的参数。
默认没有声明 connection pad 的比特可以没有外部 pins，这本身不是生成失败。

因此，继承 `BaseQubit` 仅说明参数与构建方式，不足以说明器件有几个耦合位置、哪一块金属是量子岛或能否用于某一拓扑。
未来新增组件可自动发现并注册，但自动连接必须再提供经过验证的功能 profile。

主要源码入口：

- `src/qiskit_metal/qlibrary/core/base.py`：参数继承、构建、qgeometry、pins。
- `qlibrary/core/qubit.py`：动态 connection pads。
- `qlibrary/core/qroute.py`：共享设计中的端点、leads、route 几何与网络。
- `qgeometries/qgeometries_handler.py`：poly/path/junction 表。
- `toolbox_metal/parsing.py`、`designs/design_planar.py`：变量、单位与设计。
- `renderers/renderer_gds/gds_renderer.py`：path 厚度、圆角及导出语义。

### pin 是截面，不是器件功能名称

Metal pin 含实际 `middle/normal/tangent/width/gap/chip/net_id`。
`add_pin` 的两点根据 `input_as_norm` 表示截面或沿法线的线段，不能简单取原始几何最后一个点，或从 north/readout 等名称推断方向。
适配器直接读取计算完成的 middle 和 normal，并将 design unit 转为米。
本地默认单位是 mm，v4 使用 m；两者之间明确乘以 0.001，旋转与摆放只应用一次。

比特的 claw/pad 通常已在器件内部与量子岛形成电容耦合。它的外部 pin 是该连接器导体的 **electrical CPW 端点**。
从这个 pin 到耦合器应接 CPW，不能把它当作裸岛边缘，再重复放置一套电容耦合接口。
同理，`CapNInterdigital` 的两个 pin 分属两块隔离电极，中间是内部电容；把两侧合成一个 DC net 会短路掉器件模型。

### 几何与结

| Metal 数据 | v4 处理 | 保留的含义 |
| --- | --- | --- |
| poly | 实际多边形，转换为米 | 岛、连接爪、刻蚀区域等 |
| path | 调用该版本原生 GDS renderer 的路径转换，再多边形化 | width、fillet、端帽与转角；不是零宽中心线 |
| subtract | 写入几何表的 subtract 字段 | 地平面开窗/刻蚀，不能当金属 |
| helper | helper 几何 | 不进入加工掩膜 |
| junction table | `junction_model` helper + 计算模型输入 | 仿真电感薄片/线段；不自动变成加工 JJ |
| layer/chip | 显式语义层绑定及单片映射 | 未映射加工层拒绝；多片组件要求独立适配 |
| pins | `Terminal(interface="electrical")` | 原生位置、方向、截面和网络身份 |

Metal 的仿真 junction 与 QFoundry 的实际结/补丁不是同一东西。
即使目录中存在 `jj_dolan`、`jj_manhattan` 几何，也仍需目标工艺确认层、双角蒸镀、overlap、补丁与电极接触规则。
本轮没有用 QFoundry 结填补 Metal 的工艺缺项。

原生 ReadoutResFC 默认生成一个 `ro_etch_1` 零面积退化多边形。
审计如实报告 invalid geometry；它的源 WKB 保留在导入模型，整数网格区域为空，导出报告明确列出无面积项。
有非零区域的非法多边形拒绝导出，不调用隐式几何修复。
大型曲线多边形使用原整数顶点三角剖分，避免 GDS 写入器自动分片产生取整差分。

## 目录覆盖与功能分级

当前自动发现 **48 个组件**，排除 core 基类，包含 user_components 的 BridgeFreeJunction 和 MyQComponent。
48 项均已用真实上游类生成，通过原始 GDS/OAS 区域读回，并逐项导入 v4 比较几何区域、生成计算请求版本。
逐项导入使用显式 review 层绑定；不是 48 种完整芯片的验收。
QRoute 类使用两个原生 launchpad 端点；RouteAnchors/RouteMixed 另提供一个显式锚点，RouteMeander 使用 8 mm 长度。
OpenToGround/ShortToGround 可以只有 pin，没有实体多边形。

| 原生目录 | 数量 | 代表组件与接入判断 |
| --- | ---: | --- |
| qubits | 15 | Pocket 系列、Cross/CrossFL、Concentric、Star 等；也含 JJ、SNAIL、SQUID_LOOP，目录名不等于完整比特功能 |
| couplers | 5 | CoupledLineTee、CapNInterdigitalTee、LineTee、TunableCoupler01/02；各自耦合机理和端口数不同 |
| lumped | 4 | CapNInterdigital、Cap3Interdigital、CapFingerInFrame、ResonatorCoilRect |
| resonators | 2 | ReadoutResFC、ResonatorLumped；其他 CPW 谐振器可由 QRoute 与端接组合 |
| tlines | 8 | PolylineCPW、各类 Route、Airbridge；Airbridge 还需要多层工艺确认 |
| terminations | 5 | Launchpad 三类、OpenToGround、ShortToGround |
| sample_shapes | 7 | 形状和示例组件，同样进入来源目录 |
| user_components | 2 | BridgeFreeJunction（多层工艺需显式绑定）、MyQComponent |

应分别记录四级能力：目录可发现、几何可生成、功能接口已适配、系统装配已验收。
当前全部达到前两级；三种比特的邻接 CPW 接口、一个原生固定电容结构与一种跨片读出结构完成了受限阵列验证。
通用 `MetalLayout` 进一步提供所有目录器件的共享会话装配；电气连接按真实端口检查，跨层或无 pin 器件须显式适配。器件可在布线前替换和对齐，不能对任意物理组合无条件承诺成功。

### 通用组合流程

`edaq.layout.metal_composition.MetalLayout` 复用 v4 `ConnectionPlan`、`PortBinding`、`Endpoint`，不新增 circuit 编排命名。

1. `add()` 选择 native model、options 和 PDK role；QRoute 依赖同一会话内先行组件。失败构建清除新增组件、pin 和几何，重名拒绝。所有非 helper 层须显式映射到 PDK。
2. `interfaces()` 查看真实 pin、宽/缝隙、层及物理区域。`replace()` 用候选会话原子重建；`align()` 依照真实 pin 法向与坐标旋转平移。已布线后必须重建装配并重新解析连接计划。
3. `place_topology()` 以真实 native 包络及 PDK 路由空间计算保守步长；允许每节点选不同型号，不强制继承同一比特几何。
4. `connect()`/`route()` 检查单片/单层、PDK 截面、端点占用、法向访问、圆角空间；有限可见图搜索绕开器件及已布线完整 CPW 包络。路线创建后再用 native 渲染几何检查。不可达、交叉、错位或截面不符返回错误并回滚该路线。
5. `couple()` 选择具体 native 导体区域，记录电容/电感场耦合意图及几何间距，进入现有物理 field links 和统一计算快照；不伪造端口或标定 C/M/g。
6. `to_design()` 按真实 native 导体连通性合并 DC nets，避免把 capacitor 两电极或 CoupledLineTee 的隔离支路短成同网。`write()` 校验后导出 review GDS/OAS 并读回；review datatype 使用 `4 × PDK datatype + kind`（kind：导体 0、subtract 1、helper 2、模型结 3），同时在 manifest 保留目标层、datatype 与极性。该编码不是制造掩膜。

已执行的异构组合包括 TransmonInterdigitated、CapNInterdigital、CoupledLineTee、ReadoutResFC、LaunchpadWirebond，四条自动线路形成三个实际 DC 网络。另覆盖障碍绕行、斜向 pin、PDK 截面替换、OpenToGround/ShortToGround 实际端接和错误回滚。

目前采用保守的顺序平面路由；器件级工艺 DRC、全局布局优化、自动 taper、跨层转换和物理耦合求解尚未自动化。空缺 PDK 材料/膜厚/结工艺保持未知。详细教程见 `tutorials/09_metal.ipynb`，全量 pin/层矩阵由 `tools/verify_metal_catalog.py` 写入 `<外部状态目录>/artifacts/metal_catalog/integration_matrix.md`。

需要单独处理的原生器件：

- `TunableCoupler01` 源码标记 WIP，提供 Control/Flux，不是可以直接替换两比特耦合桥的两个对称端口。
- `TunableCoupler02` 提供 pin1/pin2/fbl，源实现的 pocket subtraction 被注释；必须验证实际电极与地的隔离，再考虑拓扑边适配。
- `CoupledLineTee` 是读出/馈线耦合结构，不能根据所在 couplers 目录就用作 qubit-qubit 耦合器。
- `TransmonCross` 的 south arm 同时靠近 junction；添加 south connector 必须结合目标工艺重新验收。CrossFL 还占用 flux 空间。
- `PolylineCPW` 按绝对 points 绘制，不应用 pos_x/pos_y，不执行碰撞规避；包装器拒绝对它设置非零 v4 pose。
- `RoutePathfinder` 等局部路径算法不提供整个 Q36 的无交叉保证。
- 未接 pin 的 open/short 必须按原生 renderer 或显式端接几何实现。仅写 `unused="open"/"grounded"` 不会生成正确末端。

## 与六模块架构对齐

| v4 模块 | Metal 的角色 | 责任边界 |
| --- | --- | --- |
| topology | 不替代拓扑设计 | 继续使用用户自定义或算法生成的 TopologyGraph，不能从坐标相邻关系偷偷补边 |
| equivalent_circuit | 提供器件原生参数、内部耦合关系、仿真结输入 | 通过 CalculationRequest/Result 接真实计算后端，不能从形状生成成功推定 C、L、g、频率已正确 |
| devices | MetalComponent / ComponentLibrary | 参数检查、真实几何/pin、profile 与功能端子适配 |
| electromagnetics | 可扩展为 Metal HFSS/Q3D 等后端的输入来源 | 现有统一计算契约仍有效；本轮未安装/运行这些求解器 |
| layout | 选择符合接口机理的装配/布线策略 | v4 负责包络、端点分配、路径规划、碰撞和结果验证，原生组件只负责局部几何 |
| pdk | MetalCatalog + MetalProvider + Technology | 来源库和工艺可分离；换工艺需要重新映射层、截面、结与规则 |

实际代码入口：

- `edaq/pdk/metal/catalog.py`：源码发现、参数模板与 SHA256 manifest。
- `edaq/pdk/metal/runtime.py`：真实 DesignPlanar/共享 MetalSession；无需 Qt 或商业仿真器。
- `edaq/devices/metal_component.py`：v4 包装、显式角色绑定、共享设计导入。
- `edaq/pdk/metal/export.py`：带芯片、原生层和几何语义的 review 导出。
- `edaq/layout/metal_prototype.py`：受限网格装配及导体/端点检查。

独立 v4 组件修改参数后重新运行原生 make；从共享 MetalSession 导入的是不可变快照。
原生组件后来 rebuild 不会偷偷改变 v4 几何。修改共享装配应重新构建并重新导入。
原生 options、变量、单位、仿真 junction 和源信息进入 `layout_snapshot`，参与计算请求版本，供计算后端读取。

### 统一接口下一步如何扩展

现有 `Terminal`、`Connectivity` 和 `ComponentLibrary` 继续作为公共数据边界。
公共契约已经落在 `edaq.interfaces.plans`；它们不替代现有 `Connectivity`，而是把型号能力和一次拓扑关系的端点选择显式记录下来。
后续增加能力时应扩展这些契约，而不是为每个新库复制一个完整编排器。

| 契约 | 内容与用途 |
| --- | --- |
| `DeviceProfile` | 型号、结构 pin 角色、内部关系、接口机理和工艺资格；`MetalCatalog.profile()` 只报告结构 electrical pin，不猜 coupling/readout。对 `QRoute`，profile 会在共享 `DesignPlanar` 中显式创建两个 `LaunchpadWirebond` fixture 后读取原生 `start/end` pin，不依赖空的默认 `pin_inputs` |
| `ConnectionPlan` | topology 关系到真实端子的分配、route 模型和外部机理；可检查芯片、接口、角色和相反法线 |
| `PortBinding` | 一侧真实 `Endpoint` 的角色、机理和方向容差 |
| `DeviceProfileRegistry` | 按型号注册和查询能力；缺少能力会 fail fast |

建议流程：TopologyGraph → 型号选取 → 根据 topology 实例化需要的 connectors → 摆放 → 联合分配端口 → `ConnectionPlan` → 分机理布线 → 统一验证/导出。
当前计划契约已经用于 Metal 结构 pin 的单元验证，但尚未替换 `build_layout` 的既有 QFoundry coupling resolver；两套接口的边界保持清楚。
当前 `interfaces.connections.resolve_couplings` 只实现岛边电容接口，应在外侧增加机制分派；保留其现有检查。
electrical CPW 使用端点同片、法线相反、截面匹配和导体连续检查；截面不同需真实 taper，不能只改 Terminal.width。
跨片 readout 使用岛和耦合 patch 的实际区域与投影检查；同片 readout 使用独立的 planar coupling profile。
仿真与等效电路必须读取内部耦合关系，避免把内部电容和外部 CPW 重复建模。

## 36 比特验证与完整 Q36 的迁移

### 已完成的受限阵列

`examples/14_metal_topology_layout.py` 使用标准 `generate_topology("grid", rows=2, columns=2)`，其底层构建函数也接受自定义稀疏网格拓扑。
没有连接的方向不创建 connection pad；孤立节点仍保留完整原生量子岛/开窗，不添加虚假的外部 pin。

混合配置轮流放置三种比特。以下历史回归数据来自显式指定 `--rows 6 --columns 6` 的阵列，每种比特各 12 个。

- Pocket6：loc_W/loc_H 明确分配四个方向，侧向 pin 的真实高度会影响 CPW 路径。
- Cross：由 connector_location 选定四个方向，实际 pin 由 native make 计算。
- Star：8 arms，四个 cardinal arms 接邻居；junction 使用另一个 arm，保留结构差异。

每条拓扑边使用一个原生 CapNInterdigital，按其两个实际端点居中和旋转，再连接两段原生 PolylineCPW。
两个电极保持两个独立 DC 网络，内部电容存为明确的 planar field relation。
每个比特配一个 carrier 上的 ReadoutResFC，投影点选择实际岛金属内点，验证其也在谐振腔 patch 内。
`readout` 原生 pin 是远端 CPW 端点，不拿它当 coupling patch 中心。

当前验证结果：

| 项目 | 结果 |
| --- | ---: |
| 比特 / 拓扑边 | 36 / 60 |
| 原生固定电容耦合器 | 60 |
| 原生 CPW / 读出谐振腔 | 120 / 36 |
| 路由端点位置、方向、截面与接触检查 | 240 |
| 独立导体组 | 204 |
| 意外导体接触、缺省间距违规、投影错误 | 0 |
| GDS / OAS 区域读回差分 | 0 / 0 |

导体检查先将各组件金属合并到 1 nm 整数网格，再按预期连接建立导体组，使用空间索引检查不同组的真实多边形距离。
检查允许 2 nm 数值容差，缺省最小间距为 1 µm。它没有验收完整地平面连通性、地桥、阻抗、频率或耦合强度。
另外用三种比特 × 两种电容几何（finger_length=0/20 µm）验证双节点换型，测试还主动注入开路/碰撞来验证检测有效。

报告：`<外部状态目录>/artifacts/metal_grid/verification.json`；物理网络：`connectivity.json`；实际原生几何图：`preview.png`。
`full_q36_reproduction=false` 与 `fabrication_released=false` 保留在报告中。

### 完整信号装配

完整复现应保留原设计的 36 节点/60 边、控制能力、读出分组、封装端口、跨片接口和验证覆盖。
换成 Metal 器件后，形状与掩膜必然改变；验收应比对功能拓扑与几何规则，不能继续要求与旧 QFoundry mask XOR 为零。

`examples/15_metal_full_layout.py` 使用独立 `build_metal_q36` 策略，输出 `<外部状态目录>/artifacts/metal_package`。其功能 profile 为可调 Pocket6 + 固定 interdigital capacitor；下表记录同样指定 6×6 时的回归规模。

| 内容 | 数量 / 实现 |
| --- | --- |
| 比特 / 固定耦合器 / 读出谐振腔 | 36 / 60 / 36 |
| drive / qubit flux | 36 / 36 |
| feedline / wirebond 端口 | 6 / 84 |
| CPW | 270 段，468 项端点检查 |
| 实际 DC 网络 | 234，独立检查真实金属接触连通性 |
| 金属层 | 每片仅原生 layer 1，无虚构控制层或逐网络图层 |

`squid_pocket` 将原生 SQUID_LOOP 的**所有**电极多边形组合进 Pocket6，删除原单结 helper，再加入两个仿真 JJ sheet。原生库把断开的两个 SQUID 电极展开成两行，适配器必须完整保留。验证器在仅用于分析的两结闭合模型中寻找实际回路孔洞，检查 flux 投影在孔内；输出制造几何仍不包含这些 helper。该组合未标定 Ic、结电容或互感。

drive 投影选择实际下岛内点，载片末端使用真实电容 patch 和开口刻蚀帽。flux 对准实际 SQUID 孔，载片导体真实接地；不能把名为 flux 的 connection_pad 当作磁通回路。读出使用原生 ReadoutResFC 的远端 pin 连接 CoupledLineTee 的 secondary；primary 与 secondary 保持不同 DC 节点并记录内部场耦合。

每行按 x 坐标分成左右内部逃逸通道，靠外侧的目标占更高通道，所有控制、flux 和读出导体使用统一的同层几何检查。`build_metal_q36(package_layout="four_sides")` 为默认策略：共享 `plan_perimeter_fanout` 保留出口顺序，在阵列外的独立走线区域通过嵌套转角把所有封装端点共同均分到四边，每边数量差至多 1。完整 Q36 的 84 个端点为上下左右各 21 个；原生 LaunchpadWirebond 按实际 `tie` pin 旋转到对应的 inward normal。规划器检查固定半径圆角后的完整 CPW 包络和地金属间隔，最后仍需原生渲染、连接、接地与读回检查。

最小封装节距 `pad_pitch` 缺省为 210 µm；实际焊盘根据最终载片每条边的可用长度等距展开，预留角部和边界空间。内部控制通道缺省采用至少 150 µm，并随 PDK 半径/间距增加，二者不再绑定。共享规划器的 `minimum_die_size` 接受已有载片尺寸下限，返回 `edge_pitch_m`、角部预留和所需尺寸；端点展开也经过完整 CPW 包络检查。默认阵列 pitch 为 4 mm。四边策略按周边扇出包络扩大载片，保持主片器件、投影和连接身份；它不把内部路由自动变成任意方向的全局最优逃逸。增减节点或边会重新计算连接端口、内部通道、边分配、线路和地接点预留。小于 3.6 mm pitch、内部通道容量不足、截面不符或不支持的层绑定会明确拒绝。`package_layout="two_sides"` 保留旧的两侧焊盘策略。

QFoundry/ReferenceTestProvider 的 adaptive `RoutingPolicy` 复用相同周边规划器和实际旋转的焊盘；默认四边分配。指定 `carrier_die` 时若扇出超出尺寸，显式报错；不指定时按包络扩大。`fixed_v1` 保留两侧参考掩膜，需要四边封装应选择 adaptive。四边掩膜采用原整数顶点三角剖分处理孔洞，以避免旧的 x 向切缝在转角曲线上产生读回差分。

部分上游 tee/launchpad 的 make 没有向 add_qgeometry/add_pin 传递 chip。完整装配显式映射到 carrier，并在导入元数据保存映射原因，原生库文件保持原样。

验证覆盖几何快照、端点坐标/法线/截面、实际网络连通、异网间距、最小导体宽度、片内包络、投影、开路/接地终端、意外接地及封装清单。报告还列出各片地平面的独立区域数；地回流跨片连接、凸点/键合与阻抗等仍需真实工艺和电磁证据。

完整网格的主片有 26 个地金属区域，载片有 1 个。`ground_contact_plan.json` 为每个主片区域预留至少两个跨片接地点，检查整个预留包络落在两片实际地金属内、避开信号，并检查候选连接图覆盖所有区域。预留半径 40 µm 和净空 20 µm 是显式的布局预算，属于待工艺确认的假设。此计划不创建 UBM/凸点层，报告保持 `physical_contacts_created=false`、`bonding_qualified=false`，不能把候选图连通当作已有的物理回流网络。真实 bonding adapter 生成几何并验收后才能申请相应工艺／EM 资格。

现有 scpd 两款完整实例继续使用原入口；新增原生阵列使用独立策略。
Metal TunableCoupler01/02 的完整受控阵列仍需单独 profile；目录可生成不等于已完成全芯片接口资格。此完整策略不宣称支持任意 Metal 比特或可调耦合器替换。

## 工艺缺省与换 PDK

Metal_Defaults 明确标记 `unqualified_defaults`：1 nm 网格、1 µm 最小线宽/间距、公共 CPW 缺省 10/6 µm、弯曲半径 50 µm、
effective_permittivity=6.345。原生器件自己的参数和圆角仍由原生模板决定，不能据此声称每段 CPW 都使用公共缺省。
当前 prototype 的转角参数为 25 µm，并受原生最短段限制；工艺曲率与所有最小特征尺寸验收仍待完善。
完整信号装配使用工艺 profile 的转角半径，缺省 50 µm；生成前拒绝容不下该半径的引出段，避免原生 renderer 静默缩小。原生器件内部曲线保持其模板定义，仍需目标工艺规则验收。
材料堆栈、真实膜厚、介损、动能电感、JJ 制造与标定、airbridge/via/bump 规则缺省为未知。
prototype 将芯片材料标为 unspecified、厚度置空；不会把 Design 默认 Si/500 µm 当作用户已选工艺。

`MetalProvider(technology=your_technology)` 可组合显式规则、CPW、层和 supported_models；不要无条件把全部 Metal 型号加入 foundry 支持列表。
换工艺要同时更新原生器件参数、层绑定、连接截面、端接、结和资格，而不是只换输出 layer 编号。
目前不支持对任意新工艺自动缩放全部原生器件。prototype 只支持 1 nm 几何内核与已定义的网格 profile，不可行间距会报错。
真实工艺资料到位后，以单器件、双节点、稀疏拓扑、混合阵列、完整 Q36 的顺序验收。

`ProcessEvidence` 统一提供材料、各片基底/金属堆栈、JJ、键合间距/对准和绑定版图版本的地回流证据。缺项或 Metal_Defaults 不能得到工艺资格。`build_em_request` 将几何、实际 package pin、工艺证据和网格策略绑定进请求版本；`qualify_em` 只调用统一 CalculationService 注册的真实后端，要求明确网格尺寸和收敛策略。当前无后端输出 `backend_unavailable`，不会生成频率、耦合或 solved 标记。

## 运行与复核

```powershell
python -m pip install -e '.[metal]'
# 使用当前本地源版本时：
python -m pip install -e ../qiskit-metal
$env:EDAQ_METAL_SOURCE = 'C:/work/EDA/qiskit-metal'

python examples/13_metal_library.py
python tools/verify_metal_catalog.py
python examples/14_metal_topology_layout.py
python examples/15_metal_full_layout.py
python examples/14_metal_topology_layout.py --rows 6 --columns 6 --profile TransmonPocket6 --output ../edaq-output/metal_pocket_q36
python -m pytest tests/integration/test_metal_adapter.py -q -o addopts=
```

目录报告位于 `<外部状态目录>/artifacts/metal_catalog/verification.json` 与 `manifest.json`。
导出文件按芯片分 top cell，保留原生 layer，datatype 0/1/2/3 分别表示金属/刻蚀/helper/仿真结，
是几何审阅交换格式；没有执行目标工艺的正负掩膜布尔合成，不应直接调用为已验收的制造文件。
已有 QFoundry `export_compiled` 与专用验证器仍按原约束工作，未对 Metal 原型关闭其检查。

全套回归使用 [开发验证入口](../development/testing.md)。布局核验结果写入各实例目录的 `verification.json`。

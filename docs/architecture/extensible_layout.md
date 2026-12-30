# 拓扑到布局：可替换组件与工艺

六个功能模块、两种拓扑入口和计算契约见 [模块边界](module_boundaries.md)。

当前实现将 QF36 的复现能力整理为一条可重新编译的设计流水线。入口是
`edaq.layout.build_layout`，输入为逻辑器件、耦合边、摆放、组件适配库、PDK
以及布线/封装策略。输出仍是 EDA-Qv4 原生 `Design`，几何保存在统一几何表中。

## 四个问题对应的工程职责

| 问题 | 当前实现 | 验证与边界 |
| --- | --- | --- |
| 更换比特/耦合器后能否连接 | `ComponentLibrary` 注册模型；`Terminal` 描述真实接口；耦合器工厂消费已分配的端点；按器件实际能力产生控制线 | 覆盖两种 QFoundry 比特、固定/可调耦合器、不同尺寸及独立测试器件；继承 `Qubit` 本身不保证兼容 |
| 拓扑先行与未用端口闭合 | `TopologySpec` 先描述边；联合分配器检查朝向、接口与容量；`unused` 描述终端策略 | 已验证删边后器件保持隔离；当前电容端是闭合岛边缘，连接时保留电容间隙。未来导电端必须实现自己的终端几何 |
| 布线能否适应规模/位置/型号 | 有序平面分区策略从真实端子、器件包络、有效 CPW 尺寸构造通道与封装扇出 | 覆盖 1×1、2×2、2×3、3×3、6×6、稀疏图、非等距横向位置与行偏移；拥挤、交叉和越界会拒绝导出 |
| 切换 PDK | `PDKProvider` 提供器件原语；`Technology` 提供规则、CPW、层语义、极性与型号支持 | QFoundry 实际原语和独立解析测试工艺均走相同流程；测试工艺不代表第二家 foundry 的加工认证 |

## 编译顺序与数据边界

```mermaid
flowchart LR
    S[TopologySpec: 器件与耦合边] --> C[型号与工艺能力检查]
    P[Placement: 米制坐标] --> C
    L[ComponentLibrary: 模型适配器] --> C
    T[PDKProvider + Technology] --> C
    C --> D[生成器件与真实 Terminal]
    D --> A[联合分配耦合端子]
    A --> G[生成耦合器与显式连接关系]
    G --> R[控制线 / 谐振器 / 总线分区]
    R --> B[可选接地凸点规划]
    B --> V[物理验证]
    V --> E[按工艺语义导出并读回 GDS/OASIS]
```

- `TopologySpec` 不携带坐标。删边、换型号和改参数在这一层表达。
- `placement` 是器件名到 `(x, y)` 的映射，单位米，必须完整且无重名中心。
- 模型参数使用现有 `Param` 和字符串单位；不支持的参数报错，避免拼错后静默采用默认值。
- 端子坐标为装配坐标。载板只在掩膜导出时做一次 x 镜像。
- 同片导体 `Net`、同片 `CapacitiveLink` 与跨片/平面 `FieldLink` 分开记录；投影重合不能替代导电连接。
- 修改逻辑输入后重新调用编译器。当前没有事务式的局部替换/增量重布线 API。

## 拓扑先行的调用方式

```python
from dataclasses import replace
from edaq.layout import RoutingPolicy, build_layout
from edaq.topology import rectangular_topology
from edaq.pdk.providers import QFoundryProvider
from edaq.export import export_compiled

topology, placement = rectangular_topology(
    rows=2, columns=3,
    qubit="qfoundry.squid", coupler="squid_bridge", pitch=3e-3,
)
# 删除两条耦合边，模型保持闭合电容边缘。
topology = replace(topology, couplings=topology.couplings[:-2])
# 在相同拓扑下更换耦合器；固定桥没有磁通控制能力。
topology = replace(
    topology,
    couplings=tuple(replace(edge, model="floating_bridge") for edge in topology.couplings),
)
# 型号或尺寸变化后重新分配真实端点并规划走线。
topology = replace(
    topology,
    devices=tuple(
        replace(d, options={"island_width": "560um"}) if d.name == "Q01" else d
        for d in topology.devices
    ),
)
design = build_layout(
    topology, placement, pdk=QFoundryProvider(),
    routing=RoutingPolicy(readout_frequencies={"Q01": 6.35e9}),
)
export_compiled(design, "../edaq-output/custom_topology")
```

`TopologySpec` 也可以直接用 `DeviceSpec` / `CouplingSpec` 构建任意邻接关系。
逻辑图可表达的连接不等于当前平面摆放一定能实现：没有相向端子、端口容量不足、
器件尺寸占满连接空间或平面路由冲突时会给出错误。`left_terminal` / `right_terminal`
可显式选择多个同侧端子中的一个，不指定时按能力、方向和距离联合求解。

## 导入新的组件类型

类继承用于分类和代码复用；物理兼容性由适配器承诺并经过几何检查。
新比特适配器需完成以下职责：

1. 实现原生 `Component.make()` 和参数定义，将实际导体及隔离包络写入几何表。
2. 发布端子的位置、外法线方向、所属芯片/节点、`role`、`interface`、`capabilities`、
   `max_connections` 和 `unused`。
3. 当前布线策略要求一个 `drive/capacitive_projection` 和一个
   `resonator/capacitive_projection` 目标。需要磁通的器件另发布
   `qubit_flux/inductive_projection` 或 `coupler_flux/inductive_projection`。
4. 各耦合端发布 `coupling/capacitive` 接口。被选端子需与另一器件端子相向，
   当前方向容差为与中心连线不超过 45°，两端法线互为反向。
5. PDK 必须声明支持该模型，并提供其使用的物理原语和工艺层。

已有独立适配示例是 `edaq/elements/qubits/contract_island.py`：端子名为
`east/west/north/south/microwave/sense`，无需沿用 QF36 的端子名。
它是电容契约测试器件，没有 Josephson 结，不能作为可工作的量子比特发布。

注册入口如下，其中 `MyQubitAdapter` 是按上述契约实现的类：

```python
from edaq.layout import default_library
from edaq.devices import ComponentModel

library = default_library()
library.register_device(
    "my_qubit", ComponentModel(MyQubitAdapter, "my_process.qubit")
)
# build_layout(..., pdk=my_provider, library=library)
```

耦合器通过 `register_coupler(name, factory)` 注册。工厂签名为
`factory(design, coupling_spec, left_terminal, right_terminal, gap)`，需返回组件，
并创建其真实电容连接关系。现有 `bridge_factory` 支持固定单导体桥和独立双岛
SQUID 桥：先在两个器件边缘沿法线偏移所需间隙，再由端点决定耦合器位置和臂长。
不能通过给所有耦合器附加一个虚构 `flux` 端口来统一接口。

当前桥形状面向轴对齐端子，不支持任意角度器件；SQUID 保持蒸镀方向并拒绝旋转。
多端口或不同耦合机理应注册自己的工厂和验证规则。

走线通过 `library.register_route(name, factory)` 注册，使用
`RoutingPolicy(route_model=name)` 选择。工厂签名为
`factory(design, name, **route_options)`，由适配器把标准的 `points`、`package_ports`、
`width/gap/radius`、`role`、`target/target_terminal`、`launcher_style` 等参数翻译为
新走线类的参数。返回组件须实现 `edaq.core.routing.RoutedComponent` 结构契约：
保存实际中心线、封装位置、用途及目标，提供长度查询和端子添加，并发布
`start/end/package_i` 端子；几何写入标准 `base_metal` 导体/包络。
验证与导出按这一契约识别路由，不要求继承 `QF36Route`。

控制线、谐振器和总线通过同一工厂的 `role` 区分，因此适配器可以为不同用途
选择不同实现。当前导出分割策略要求载板基础层来自这些路由及其包络；完全不同的
多层读出结构需要扩展掩膜后端和验证，不能仅靠满足 Python 属性检查获得物理兼容性。

## 未用端口的物理意义

当前 QFoundry 比特及测试器件的耦合端子是电容岛的完整边缘，`unused="sealed"`。
删除边不会在负掩膜中挖出悬空通道；连接也不打通直流金属，而是在相邻器件间保留
工艺电容间隙。验证器从当前几何重新解析掩膜，检查器件导体仍与地隔离，以及每个
已连接器件间的实际最小间隙。

`unused` 状态不是自动绘制封口的命令。将来导入需要金属短接、接地或开口终端的
组件，必须在适配器中实现相应几何和验证；仅修改字符串不构成物理实现。
`required` 端口未连接和容量超限会失败。

## 布线策略的支持范围

`RoutingPolicy` 控制通道、焊盘间距、弯曲半径、芯片大小及读出频率。
`adaptive` 策略保留按行分区的控制通道和读出区域：

- 根据器件真实包围盒决定外侧接入及封装扇出位置；控制目标来自实际端子。
- 同侧按端子横向位置排序，近边缘目标占用较浅通道；耦合器型号决定是否增加磁通线。
- 通道间距至少容纳 `width + 2*gap + min_space`；线宽、间隙和半径来自选定工艺。
- 谐振器长度使用有效介电常数及读出频率，按有效弯曲半径求解；默认按行内列号
  从 6.1 GHz 起每列增加 0.12 GHz，可全局设置或逐器件覆盖。
- 空间不足、转弯无法容纳、信号交叠、间距不足或越过芯片边界时拒绝结果。

`fixed_v1` 是复现旧版 QF36 的专用布线策略，保留原版焊盘/扇出尺寸和允许合并的
CPW 开口；仍检查实际信号导体无交叉及间距。通用 `adaptive` 额外检查 CPW 地桥宽度。
固定策略的存在不应成为未来组件的默认假设。

`build_layout(..., router=strategy)` 可注入另一布线策略，签名为
`strategy(design, devices, couplers, policy, *, route_factory)`；策略需创建几何、网络和
真实目标连接，随后仍接受同一物理验证。默认是 `route_bands`。当前策略支持有序
平面阵列，尚无全局自动摆放、拥塞驱动绕障重试、多层或 via 路由。
改变行关系或大幅增加密度可能需要另一种策略，不能承诺任意摆放都自动无交叉。
默认走线适配器仍复用 `QF36Route` 的几何实现；替换工厂与策略已有回归覆盖。

## 换一套 PDK 的操作边界

`Technology` 声明规则、语义层到 GDS layer/datatype 的映射、正负掩膜、各用途 CPW、
有效介电常数、器件支持列表，以及可选的两片 UBM/bump 层。
`PDKProvider` 提供电容岛、Josephson 结等工艺原语和来源记录。

因此切换真实 foundry 需要其 provider 和器件适配，不能只换一个目录或图层编号。
不支持的型号、缺少图层、违反线宽/间距的 profile 会失败。当前整数几何内核只支持
1 nm 网格；其他网格明确拒绝。基础金属支持正/负极性，其他层当前只支持正极性。

`ReferenceTestProvider` 使用独立解析几何，无需读取 QFoundry 电容/JJ，采用不同的
500×220 μm 电容尺寸、20/10 μm CPW、18 μm 耦合间隙、4/8 μm 最小线宽/间距、
31/2 图层和 5.5 有效介电常数。它只支持 `test.island` 和 `floating_bridge`。
这些差异用于检测编译器中遗留的工艺硬编码，不表示已有第二套制造 PDK。

封装通过独立 `GroundBumpPolicy` 启用。固定 QF36 preset 启用双片接地凸点，其他
preset 当前默认不启用。无法在两片公共地及净距条件下覆盖每个地岛时，验证失败。
封装尺寸当前以 `_um` 字段表达，其他公开版图长度采用米。

## 版图导出与回归

日常项目使用 [2×3 工程](../../examples/projects/grid_2x3.json)。36 比特基准与复现命令见 [冻结版图回归](component_interface_design.md)。

每次导出都重新验证当前几何，随后逐层读回 GDS 和 OASIS 并做区域 XOR 比较。
`design.json` 记录输入拓扑、摆放、型号/参数、端子、网络、连接、工艺规则和来源；
`verification.json` 记录检查证据。`assembly.png` 使用装配坐标显示两片。
导出器对分割结果先做归并校验，正掩膜的孔洞使用保留原始顶点的约束三角剖分
（Shapely ≥2.1）。读回结果与编译源掩膜比较，避免仅与待写分片一致却遗漏网格变化。

固定耦合复现的独立检查器只把 archived scpd GDS 当作外部回归 oracle；运行时构造
器件和布线不导入 scpd 设计模块或读取其输出。对照报告分别记录基础层、结、补丁、
两片 UBM 与凸点层的差分面积；不比较辅助文字、写场及标记层。

## 验证责任及后续工作

`tests/integration/test_compiler.py` 覆盖型号/尺寸替换、可选磁通能力、稀疏拓扑、
端子容量和朝向、未用电容端保持闭合、规模和摆放变化、独立工艺、正负掩膜、
PDK 半径/读出频率、走线适配器/策略注入、非法参数、重建状态及失败时阻止导出。
两种完整 QF36 preset 也作为慢测试运行。

当前物理检查包括载板全部信号对、工艺间距、现代 CPW 接地隔离、器件隔离、
真实电容间隙、结电极—补丁—岛接触、磁通末端接地、投影目标、谐振器长度、
封装端口唯一性、基础层线宽/间距/芯片包络，以及启用时的凸点覆盖与净距。
通用结检查当前聚焦电极/补丁/岛接触；冻结 TQTC 验收中更详细的氧化重叠面积和
电极旁路检查尚未全部推广为跨 PDK 的验证插件。

下一阶段应按新增器件/工艺需求扩展路由策略、读出结构和验证插件，并补足
增量布局；当前计算交换已有带单位、PDK 来源与设计版本的公共契约。当前产物用于工程几何审查，
`fabrication_released=false`；EM/电气标定及 foundry signoff 不在本轮几何验证范围内。

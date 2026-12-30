# KQCircuits 与 EDA-Qv4 的兼容边界

## 接入结构

KQCircuits 以原生 PCell 库的身份进入 v4，不转写上游器件形状，也不把目录分类直接当作拓扑功能。

- `KQCatalog` 发现 elements、qubits、junctions、chips 和 test structures，读取继承参数，生成源码/静态资源哈希，并逐项运行默认参数构建审计。
- `KQSession` 在同一 KLayout 数据库里创建 PCell 和依赖；`KQCell` 保留原生实例、参数、face/layer 以及变换后的 reference points。
- `KQComponent` 把单 face PCell 导入 v4 组件模型。抽象类保留在目录但不应选为器件，reference-only 模型不会伪造金属或电气端口。
- `KQProvider` 将 KQ face/layer 与可替换的 `Technology` 对齐。缺少的工艺数据保持未配置，默认状态是 `unqualified_defaults`。
- `KQLayout` 使用共享的 topology placement、`ConnectionPlan`、区域耦合和保守平面 CPW 路由。原生 WaveguideCoplanar 的 `a/b` 端口在组合接口中别名为 `start/end`，并在 `native_name` 中保留原名。

当前本地源码目录有 80 个 PCell。默认参数审计中 77 个直接生成几何或端口，`NoSquid` 只产生 reference points，`Qubit` 与 `TestStructure` 是抽象基类；这些状态会按实际源码重新审计，不能仅从源码文件数推断可组合数量。若必需静态资源缺失，审计会失败。完整 KQCircuits checkout 应通过 `EDAQ_KQC_SOURCE` 选择，避免仅依赖缺少 `font_polygons.oas` 的不完整安装副本。

QFoundry 和 KQCircuits 共用 `kqcircuits` 上游 Python 包名。QFoundry 的几何辅助模块与原生 PCell 装配在首次导入时调用相同的源码解析器；目录审计会校验已加载模块与 catalog 根目录一致。若进程此前加载了另一套源码，会明确报错，必须在新进程中选择单一来源。

## 接口和几何

KQ PCell 的 `options` 保持原生微米和 KLayout 类型；v4 的放置、route、gap 约束使用 SI 米。放置变换只在 `KQSession` 包装层施加一次。端口方向只从对应 corner refpoint 计算；没有 corner 的 refpoint 保持 field/reference 类型。方向存在仍不等于端点可布线：共享路由器还检查实际有限导体、端口截面、所属 face、图层和出线空间。

KQ 的负性 base-metal gap mask 原样保留。有限导体仅作为连接审查几何单独解析，端口面采用 1 nm 的局部接触重叠关闭无界平面，因此允许几何容差内连接而不覆写上游 mask。导体解析通过不代表器件内部的 junction、地网或材料边界已经通过工艺验证。

目录包含比特、谐振器、电容、fluxline、waveguide、junction、TSV、flip-chip connector、chip frame 和 test structures。可连端口的器件可进入组合布局；无端口结、marker、封装资源和多面器件仍可生成及导出，但需要专门的功能接口或 per-face adapter 才能自动连接。TopologyGraph 定义节点与边。v2 项目的 KQCircuits profile 可用 model 给出默认器件，并在 devices 中按节点覆写 identifier、options、role 或 terminal_bindings。Swissmon 的 cplr0／cplr1／cplr2 可按出线方向匹配到相邻边，每个端口最多使用一次。可在 options.orientation 固定朝向，在 edge_ports 锁定一条边的两端，或用 null 留出一侧自动分配。routing-report.json 记录选定端口、角度及布线路径的检查结果。同分的端口分配需用 edge_ports 消歧。

`KQLayout.couple()` 只接受用户选定的真实几何区域，记录机制和最小区域间距，并把 field link 带入 v4 快照。它不从 KQ 类名猜测比特岛、谐振器或耦合器，也不计算电容、互感或耦合率。多面连接、via/flip-chip transition 和器件内部等效电路关系要有独立适配器。

## PDK 映射与导出

`KQProvider.face_layers` 从 KQ 默认 face 定义读取原生图层语义；布局的 `layer_bindings` 将语义名映射到当前 `Technology.layers`。导出时会将对应 KLayout layer/datatype 改写为 PDK 目标编号，拒绝多个原生层折叠到同一目标层，并在 GDS/OAS 写入后逐层执行整数区域读回。未映射辅助层保留原编号并列入报告。

默认 CPW 截面和间距只是可运行示例。材料、膜厚、基片、键合、airbridge/via 工艺、结校准和量产 DRC 没有目标 PDK 证据时保持未知。报告中的 `geometry_passed` 只表示当前受限装配几何与文件读回检查通过；`fabrication_released` 固定为 false。

## 运行与验证

```powershell
python -m pip install -e ".[kqcircuits,notebook]"
$env:EDAQ_KQC_SOURCE = "C:/work/EDA/KQCircuits"
python tools/run_tutorials.py --group kqcircuits
python -B tools/check_tutorials.py --require-execution
python -m pytest tests/integration/test_kqcircuits_composition.py -q -o addopts=
```

KQCircuits PCell/source API 有上游版本差异。切换源码后应重新执行 `KQCatalog.validate_all()`、KQ 专题 Notebook 和集成测试；禁止把不同 KQCircuits 包装进程混合使用。

## 非轴向连接与导出读回

原生非轴向端口接缝在 1 nm 装配网格上生成信号与两侧槽的重叠。独立验网对实际负刻蚀层和加金属层求导体连通。导出优先保留器件层级。若旋转层级或 GDS 孔洞切缝改变整数网格区域，仅将存在差异的层按装配坐标重新分割并再次比较，结果写入 flattened_layers。

# QF36 TQTC 组件、接口与联合布线

本文记录冻结 TQTC 复现入口 `build_qf36()` 的接口与回归基准。
可替换组件、拓扑编译、PDK 契约及另一款固定耦合 QF36 的实现见
[可扩展布局架构](extensible_layout.md)，新设计使用 `build_layout()` 或
`build_qf36_variant()`。

复现基准是当前 `C:/work/scpd/designs/qf36/tqtc/`。主目录的旧 `layout.py`
是固定耦合 v1，不能与当前 TQTC 混用。当前设计为 36 比特、60 个独立可调
SQUID 耦合器、174 条载板信号和 144 个封装焊盘。

## 职责与数据来源

| 层 | EDA-Qv4 实现 | 职责 |
| --- | --- | --- |
| PDK 适配 | `edaq/pdk/qfoundry.py` | 调用用户提供的原始 `draw_pad`、Manhattan PCell，读取 CPW XML；保留孔洞及蒸镀电极身份 |
| 器件 | `QF36Qubit`、`QF36Coupler` | 原生 Component/Param/make 接口；生成岛、结、补丁、隔离包络及明确节点的端子 |
| 布线 | `QF36Route` | 完整信号芯线、CPW 包络、渐变段、焊盘与末端接地/耦合垫 |
| 装配 | `edaq/qf36.py` | 6×6 位置、邻接关系、两侧端口顺序、分区通道与谐振器长度 |
| 掩膜 | `edaq/qf36_masks.py` | 从当前几何表重新求解负掩膜、配准凸点、GDS/OASIS 导出 |
| 验收 | `edaq/qf36_validation.py` | 逐网络交叉、间距、接地、岛/结/补丁连接和导出读回 |
| 独立对照 | `tools/verify_qf36_reference.py` | 新建 scpd 当前参考；逐器件/逐网络差分，并对 EDA-Q 输出运行 scpd 检查器 |

生成组件和版图时不导入 scpd 的设计模块，也不复制参考 GDS。两者复用同一份
用户 PDK 和 KLayout 整数几何规则；EDA-Q 的组件、拓扑、路由、几何表及掩膜
编译独立执行。参考源码和新输出的 SHA-256 写入审查记录。

## 器件构造与坐标

API 长度以米为单位，PDK 边界以微米为单位，数据库网格为 1 nm。
量子片 20×20 mm，载板 24×24 mm，阵列间距 3 mm。

| 参数 | 比特 | 可调耦合器 |
| --- | --- | --- |
| 每岛尺寸 | 420×200 μm | 280×100 μm |
| 岛间开口 | 40 μm | 40 μm |
| 外围隔离膨胀 | 30 μm | 30 μm |
| 结中心局部 x | −20、+20 μm | −20、+20 μm |
| 结指宽度 | 250 nm | 300 nm |
| 每器件的结/补丁/岛 | 2 / 4 / 2 | 2 / 4 / 2 |

电容岛直接使用 PDK `draw_pad`，不使用通用圆角矩形替代。两个 Manhattan
单元各自的基础金属接触开口都从上下岛扣除。各补丁必须只连接其所属电极与
所属岛；结的平面投影并集不能当作两岛之间的直流短路。

水平耦合器 A 岛向左上延伸、B 岛向右下延伸；垂直耦合器 B 岛朝下、A 岛朝上。
臂端与对应比特之间均为 12 μm 间隙。共 192 个结、384 个补丁、192 个电容岛。
所有结保持同一蒸镀方向；该组件明确拒绝非零旋转。

## 接口契约

| 接口 | 所属芯片/节点 | 物理含义 |
| --- | --- | --- |
| qubit `drive` | quantum / B | (−130, −140) μm 的跨片电容投影目标 |
| qubit `readout` | quantum / A | (−130, +160) μm 的跨片电容投影目标 |
| device `flux` | quantum / SQUID | (+65, +5) μm 的互感投影目标 |
| qubit E / W | quantum / A / B | 分别位于 y=+70 / −70 μm 的岛侧边 |
| qubit N / S | quantum / A / B | 上下岛外边缘 |
| coupler `qubit_A/B` | quantum / 由实际岛决定 | 水平为 A/B；垂直为 B/A |
| route start/end/package | carrier / 本网络或 GND | 同片导体连接 |

同一载板 Net 只包含该路由自己的物理端点和封装焊盘。跨片投影通过独立
`FieldLink` 记录，区分电容与互感；120 个同片岛间电容接口单独记录。
36 个谐振器到读出总线的 20 μm 平面耦合接口也显式记录。
相同投影坐标不会把两片芯片的导体合并为同一电气节点。

## 联合布线

每一侧按目标 x 排序，使越靠近边缘的目标占据越浅的控制通道。
比特 XY、比特磁通和水平耦合器磁通共用行下方的通道规划；垂直耦合器磁通
使用独立的行间通道。六个读出谐振器与双端总线位于行上方的保留区。

CPW 芯线/间隙从 PDK XML 读取，当前为 15.5/7 μm。控制线半径固定 50 μm，
谐振器 25 μm；转角切线长度为 `R*tan(turn_angle/2)`，不能容纳时直接报错。
焊盘 300×100 μm，包含渐变段与完整的 30 μm 外围开口；端口基准间距
200 μm，控制通道中心距 55 μm。驱动和谐振器具有 50×50 μm 耦合垫。
96 条磁通线末端接公共地，其余 78 条信号导体独立。

## 负掩膜与验收

基础层 `1/0 = union(envelopes) - union(signal metal)`，结 `2/0`，补丁 `4/0`。
多边形内部孔洞保持真实几何，GDS 分割不改变区域。载板仅在最终掩膜导出
进行一次 x 镜像。辅助轮廓/写场/标签及配准凸点使用与参考一致的层。

验收检查全部 15,051 对载板网络的芯线交叠、6 μm 间距和 6 μm CPW 地间隔；
检查导出掩膜重建后的 79 个载板连通分量、218 个量子片连通分量、每个结的
电极—补丁—岛接触、全部电容间隙、凸点配准和各地岛覆盖。
反例测试包含跨类别走线短接与缺失接触补丁。检查失败时导出报告并抛错。

```powershell
# Python 环境需已有 EDA-Q 基础依赖及 edaq[qfoundry]。
# 独立参考核对另需 edaq[qf36-reference] 中的 defusedxml。
$env:EDAQ_QFOUNDRY_PDK = 'C:/work/scpd/PDK_QFoundry-main'
python tools/verify_qf36_reference.py --reference C:/work/scpd --render
python -m pytest -q -o addopts=''
```

输出位于 `<外部状态目录>/artifacts/qf36/`。`verification.json` 表示本地物理几何检查，
`reference_comparison.json` 表示本次新建参考与当前输出的真实差分。
两者都不表示电气标定或加工放行；`fabrication_released=false`。

版本化的回归工程保存在 [tests/fixtures/q36.json](../../tests/fixtures/q36.json)，可用 `edaq-project build tests/fixtures/q36.json --profile qfoundry-fixed --output ../edaq-output/q36-regression` 复算。

# Flip-Chip V1

[Q36 桌面评审](../../docs/desktop.md#q36-设计评审) · [设计手册](handbook.md) · [PDK 教程](../../tutorials/06_pdk.ipynb) · [64 比特复现](#生成求解核验和打包)

`Flip-Chip V1` 标识倒装工艺配置，`sc-chip-pdk 0.1` 标识资源包版本。复现实验还需记录工艺指纹。安装桌面依赖后，执行 `python -m edaq.desktop --q36` 可直接查看随包参考版。

| 用途 | 入口 |
| --- | --- |
| 临时读取内置工艺 | `with bundled_flipchip_v1() as pdk:`，退出时清理临时目录 |
| 打开独立工艺目录 | `FlipChipV1Provider(path)`，省略路径时可设置 `EDAQ_FLIPCHIP_V1_PDK` |
| 复查原始掩膜 | 选择 KLayout 可执行程序，在桌面“工艺初筛”页检查双片 |
| 软件升级 | 旧脚本改为从 `edaq.pdk.flipchip_v1` 导入以上接口。工具按 `tools.*_flipchip_v1_*` 命名，环境配置和自动化脚本需一并更新 |

### 快照与校验

[sc-chip-pdk 0.1 原始归档](../../edaq/pdk/sc-chip-pdk-0.1.zip) 随源码和 wheel 一同分发。SHA-256 为 `b361a7b19cce6611c5138913dbc3cfc0e2f0b3db4b7d3990850026fef7a08ee0`。解压后的工艺卡、库单元、规则文件、参考版及软件资源由 `edaq.pdk.flipchip_v1.FlipChipV1Provider` 校验。本次工艺指纹为 `4598f87ecffc3cf23333d11bcbb02bed855c9f6a1d171662ab9ed701f61527f0`。包内 legal 目录保留原许可。

## 2026-12-04 倒装设计要求与加工评审

原始工艺归档发布于 12 月 3 日。12 月 4 日 20:57 完成的四版 Q36 读出方案作为工程参考随 EDA-Q 分发。当前工作树手册补充了线间铟柱与读出腔跨片检查。[设计手册](handbook.md) · [EDA-Q 产线 skill](../../.agents/skills/flipchip-v1-pdk/SKILL.md)

| 项目 | 四版采用的设计与检查方法 |
| --- | --- |
| 布线间距 | 普通异网槽边地宽 ≥50 µm，四版最小值均为 52 µm。工艺卡的窄地起始值为 3 µm。局部射频耦合窗口按网络对和矩形范围登记。普通控制线和馈线另统计地宽 ≥100 µm 的长度占比。 |
| 铟柱与装配 | 槽边净距严格大于 100 µm 时在双片共地区布柱，柱径 30 µm、UBM 直径 50 µm、中心距 ≥250 µm。线间 UBM 距载板槽边至少 25 µm，距桥跨至少 30 µm。80 µm 退让用于宽地铺点。量子片、载板和装配版按对应层回读坐标。 |
| 焊盘及引线 | 同边中心距 600 µm、宽 200 µm，两个 50 × 50 µm 的键合落点内净距 50 µm，分别核对信号和地落点的包含关系。 |
| 腔方向与耦合 | 原向蛇形与侧向引出各有直接读出和独立带通滤波两版。装配局部坐标下，左右三列采用相反的 x 符号。两端开放半波腔，局部耦合芯线宽 8 µm、中心距 16 µm。逐对检查完整读出腔、滤波腔与 60 个耦合器两臂的投影及最近边距。 |
| 读出验证 | 设计载频为 6.10 至 6.70 GHz，间隔 120 MHz。直读目标 κ/2π 为 1 MHz，取绝对条件频差约等于线宽。滤波版目标 g/2π 为 180 MHz、κ/2π 为 5 MHz，Purcell 通道寿命参考 200 µs。报告同时列掩膜窗口、端接、求解阶次和 9/10/11 µm 公差结果。 |
| SQUID 与可调耦合 | S1–S5 的整环正常态模型阻值依次为 7.789、6.830、7.3125、6.437、6.098 kΩ。每批四线实测值、温度和批次分别填写。12 月 3 日参考包的 16 页报告含横纵两个三器件局部模型共 902 个静态偏置点。 |

下表为 Q14 在名义 10 µm 片间距、硅模型及 50 Ω 端接下的局部结果。上游文稿分别保留可编辑版与同版 PDF。

| 方案 | 加载频率（GHz） | g/2π（MHz） | κ/2π（MHz） | 上游 14 页评审 |
| --- | ---: | ---: | ---: | --- |
| 原向直读 | 6.340 | 60.55 | 1.0005 | [PDF](readout-four/axial-direct/加工评审说明.pdf) · [PPTX](readout-four/axial-direct/加工评审说明.pptx) |
| 原向滤波 | 6.340 | 146.27 | 4.9989 | [PDF](readout-four/axial-filter/加工评审说明.pdf) · [PPTX](readout-four/axial-filter/加工评审说明.pptx) |
| 侧向直读 | 6.340 | 60.52 | 1.0004 | [PDF](readout-four/side-direct/加工评审说明.pdf) · [PPTX](readout-four/side-direct/加工评审说明.pptx) |
| 侧向滤波 | 6.340 | 146.25 | 4.9989 | [PDF](readout-four/side-filter/加工评审说明.pdf) · [PPTX](readout-four/side-filter/加工评审说明.pptx) |

直接读取内置快照的方向和通道，无需预先解压。几何表按比特编号索引，电气表还要指定片间距。每版保留 36 个名义通道及 Q14 的两个附加角点。

~~~python
from edaq.pdk.flipchip_v1 import bundled_flipchip_v1

with bundled_flipchip_v1() as pdk:
    r = pdk.readout_reference("side-filter")
print(r["process_request"]["bump"], r["q36_design_rules"])
q14 = next(row for row in r["geometry"] if row["q"] == "Q14")
nominal = next(row for row in r["electrical"] if row["q"] == "Q14" and row["gap_um"] == 10)
print(q14["orientation"], q14["res_length_um"], q14["filter_length_um"])
print(nominal["loaded_readout_GHz"], nominal["g_over_2pi_MHz"], nominal["kappa_over_2pi_MHz"])
~~~

换版时将原始归档解压到新目录，避免混用同名 0.1 的历史文件。在仓库根目录用 `python tools/sync_flipchip_v1_readout.py "<scpd 项目根目录>"` 从四个上游 ZIP 复现数据及报告。同步器核对逐文件 SHA-256，记录工艺卡、参考包、评审来源及报告摘要。逐柱三维回流、整片封装模态、材料损耗与平台压合计量仍需专项验证。

## 既有 Q64 工程与交付

五套已归档交付使用先前工艺指纹 `0262d01c1edd06e1cd56a793d13e26b46cf01cf19543c46f415e44351193c533`。新版生成的结表给出整环模型阻值并注明等支路换算条件。Q36 四版的局部电性能数据只对应其原掩膜。

五个 profile 均从 8×8 全最近邻拓扑出发，每片含 64 个可调比特、112 个可调耦合器、352 支结。原生库提供比特和耦合器的电容岛，工艺模板提供结、接触、耦合臂、桥、凸点和掩膜层。每个 profile 的量子片几何分别重建。QFoundry 使用 Transmon，Metal 使用 TransmonPocketTeeth，SQDMetal 使用 Xmon，KQCircuits 使用 DoublePads，QPDK 使用 double_pad_transmon。

Q36 原型为 36 个比特、60 个可调耦合器、144 个封装信号端口。Q64 采用 3 mm 格距、四边各 64 个信号焊盘、600 µm 焊盘中心距。量子片为 23.76 mm 方片，载板为 47.30 mm 方片。载板曝光坐标已经做过一次关于 y 轴的镜像。四边同名端口与走线在装配坐标及掩膜坐标的对应关系见 ports.csv。

64 条 XY、176 条 Z、64 个读出腔以及 8 条贯通馈线共 312 个网络。每行 8 个读出腔，前 6 个使用参考读出模板，第 7、8 个按现有蛇形跨度的末级差值外推。比特及耦合器分别采用 Q14、C14-15 结图形和单支阻值请求。目标频率、实际结阻值、批次与测量温度分别留给电气设计或产线标定。当前局部 Q00 静电模型的两档网格可以审查电容敏感性，加载频率、单比特线宽、整片频率分配、交换关断、ZZ 和封装模态尚待对应仿真与确认。

## 生成、求解、核验和打包

从 EDA-Qv4 根目录运行。需要可导入的 EDA-Q Python 环境、所选器件库及其对应源码、KLayout 可执行文件，以及 sc-chip-pdk README 中的评审报告依赖。Windows PDF 导出使用 PowerPoint 和 pywin32，PPTX 生成使用 Node.js 和 PptxGenJS，报告审计使用 pypdf。局部求解需要 Gmsh、Palace，可用 WSL 的 MPI 安装。外部 PDK 环境变量按[教程环境说明](../../tutorials/README.md)配置，其中 SQDMetal 源码使用 `EDAQ_SQDMETAL_SOURCE`。各库安装版本或器件源码指纹随复现记录保存。

~~~powershell
Expand-Archive edaq/pdk/sc-chip-pdk-0.1.zip -DestinationPath ../edaq-output/cache/flipchip_v1-runtime
$env:EDAQ_FLIPCHIP_V1_PDK = (Resolve-Path ../edaq-output/cache/flipchip_v1-runtime/sc-chip-pdk).Path
$env:EDAQ_KLAYOUT_EXECUTABLE = (Get-Command klayout_app.exe).Source
~~~

以下命令使用新的输出目录。替换 `$profile` 可选择 `qfoundry`、`metal`、`sqdmetal`、`kqcircuits` 或 `qpdk`。在 Windows 上，请把 `$env:PALACE_BIN` 指向 WSL 内配置好的 Palace 可执行文件。使用原生 Linux 安装时省略 `--wsl-distro`，并直接指定 Palace 的路径。

~~~powershell
$profile = "kqcircuits"
$stage = "../edaq-output/cache/rebuild-$profile"
$em = "../edaq-output/cache/rebuild-em-$profile"
$out = "../edaq-output/rebuilt-flipchip_v1_q64/$profile"

python -m tools.build_flipchip_v1_q64 $profile --stage $stage --output $out --masks-only
python -m tools.verify_flipchip_v1_q64_em --stage $stage --pdk-root $env:EDAQ_FLIPCHIP_V1_PDK --out $em --palace $env:PALACE_BIN --wsl-distro Ubuntu-22.04 --ranks 2 --sizes 32 16 --order 1
python -m tools.build_flipchip_v1_q64 $profile --stage $stage --output $out --em-evidence $em --package-only
python -m tools.archive_flipchip_v1_q64 $profile --stage $stage --package $out
~~~

每步成功后再执行下一步。第一次生成掩膜时校验岛、结和补片、邻接耦合间隙、端口网络、桥、凸点、片边净距与分片 DRC。第二步从当次掩膜裁出 510 × 320 µm 的 Q00 六端子窗口，生成两档横向网格并保存 Palace 配置、原始 CSV、解析矩阵及网格比较。后续步骤校验源掩膜指纹、整理测试片、生成装配与评审文档，并逐文件验算压缩包。重建时可使用 KLayout 对对应层做几何异或。GDS 时间戳和文稿元数据可随生成时间改变。

## 包内文件与放行状态

- `masks/` 为两片分别曝光的 GDS/OASIS。`assembly/` 为镜像配准后的装配 GDS/OASIS 与配色。
- `layout-data/` 为拓扑、网表、端口、地键合位、桥、凸点、几何读回、单片 DRC、结请求和工艺绑定数据。
- `test-chip/` 为独立工艺监控片双格式掩膜和探针表。`simulation/` 为该版 Q00 实际场解。PDF、可编辑 PPTX、delivery-manifest.json 与 SHA256SUMS.txt 位于包根目录。
- 同级的 `<profile>-reproduction.json` 用于内部追踪原生库和生成环境。交接给产线的文件为对应 ZIP。

工艺卡将尺寸和结参数定为工程起始值，衬底、批次结标定、悬桥高度、凸点压缩窗口及平台正式 DRC 待确认。Q64 较 Q36 增加了载板面积和封装引脚，需按实际曝光设备、封装与键合工装复核。每包状态为 `engineering_review`，加工放行字段为 `false`。

# GeoSynth 布线

GeoSynth 是 EDA-Q v4 中可选的平面布线策略。Python 项目在 `build_layout` 中传入 `RoutingPolicy(algorithm="geosynth")`。JSON 工程在 QFoundry profile 的 `routing` 中设置 `"algorithm": "geosynth"`。默认策略为 `bands`，两种策略都使用 PDK 的 CPW 截面、圆角渲染和导出验证。[布局布线教程](../tutorials/05_layout_routing.ipynb)

```powershell
edaq-project build examples/projects/grid_2x3.json --profile qfoundry_geosynth --output ../edaq-output/geosynth/project_2x3
edaq-project verify ../edaq-output/geosynth/project_2x3 --format oas
```

整片适配沿用现有放置、读出谐振器、复用总线及四边封装扇出。载片控制线按侧边和阵列行分组，每组用 A* 搜索参考线，对相近线路尝试角平分线模板。模板受阻时先尝试局部 A*，组失败时拆小组重试，仍无可行线路时保留原有有序走廊。每条线路的选择和回退原因保存在 `design.json` 的 `metadata.geosynth.controls`。通过后再由 EDA-Q 检查实际 GDS/OASIS 多边形、电容投影端口和直流网络。

独立 `edaq.layout.plan_geosynth` 接收芯片边界、端口、障碍物和 CPW 工艺尺寸，单位统一为米。它支持 ALA 四边焊盘分配、SCC 行与端口对应、TRS 模板生成和 GCP 全局物理约束检查，也支持按现有封装指定固定焊盘对应关系。接口返回规划的 CPW 中心线和检查报告。需要版图金属、焊盘或工艺层时，由组件适配器按 PDK 渲染。

## 复现论文图 3

```powershell
python tools/verify_geosynth_reference.py
```

脚本需要同级 `tianyan_v5.3.0/156自研版图` 中可信的原始论文归档。指定项目外的 `--output` 后，可从 `figure3.png` 和 `reference.json` 查看六条线路与障碍间距。完整芯片的布线策略、读回网络与工艺检查结果见本次构建输出的 `project-report.json`。几何读回通过后仍需逐项核对原生 DRC，特别是结区曝光窗口。[GeoSynth 论文](https://doi.org/10.1109/TCAD.2026.3663259)

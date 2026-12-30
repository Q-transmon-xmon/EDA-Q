# Quantum RF PDK 接入 EDA-Qv4

`qpdk` 是 EDA-Q 内置项目后端。它使用上游 QPDK 0.4.3 注册的参数化单元、截面、层定义、材料与堆叠。原插件包 0.2 提供旧 Python 导入路径的兼容入口。

## 安装与构建

在 EDA-Qv4 根目录执行。QPDK 0.4.3 使用 Python 3.12–3.14。第二个路径对应当前工作区的 QPDK 源码。

```powershell
uv pip install --python .venv/Scripts/python.exe -e '.[qpdk]' -e ../quantum-rf-pdk-main/quantum-rf-pdk-main
.venv/Scripts/edaq-project.exe build examples/projects/grid_2x3.json --profile qpdk --pdk-path ../quantum-rf-pdk-main --output ../edaq-output/tutorials/qpdk_grid
.venv/Scripts/edaq-project.exe verify ../edaq-output/tutorials/qpdk_grid --format oas
```

也可通过 `EDAQ_QPDK_SOURCE` 指定已以可编辑模式安装的源码。省略路径时使用环境中安装的 `qpdk`。项目报告与锁文件包含工艺资源、依赖版本和适配器的内容指纹。旧插件生成的锁文件需要用原配方重新构建。

同一逻辑拓扑映射为六个原生 Xmon 与七条双端开路 CPW。每条边使用一条轴向直线，耦合臂由节点方向及朝向确定。第二排 Xmon 旋转 180°，避开各 Xmon 邻接 SQUID 的底臂。两种版图格式分别验证 13 个直流网络与 14 个容性连接的物理间隔。

## 从目录选择原生器件

```python
from edaq.core import Design
from edaq.devices.qpdk_component import qpdk_component_library
from edaq.pdk.qpdk import QPDKProvider, export_qpdk_layout

provider = QPDKProvider()
print(provider.catalog.parameters("straight"))
print(provider.catalog.cross_sections)
print(provider.process_files)
design = Design("qpdk_line", pdk=provider)
library = qpdk_component_library(provider)
line = library.devices["straight"].create(
    design, "line", pos_x="100um", native_options={"length": 250, "cross_section": "cpw"}
)
print(line.metadata["native_ports"])
export_qpdk_layout(design, "../edaq-output/tutorials/qpdk_line.oas")
```

`Design` 使用米制定位和角度，`native_options` 遵循上游工厂参数。目录支持全部公开工厂，包括用户提供 `component` 和 `transform` 的 `transform_component`。该辅助工厂接受上游组件对象或组件规格，还可用 `[倍率, 角度, 镜像, x_um, y_um]` 表示变换。`open` 和 `short` 是原生纯端口单元。原生导出保留跨面掩膜、层次结构、标签和意图层。放置端口默认成为参考点，可用 `terminal_bindings` 显式声明其电气用途。

## DRC

`edaq-project build` 可接受 `--drc-executable` 指定 KLayout，运行 EDA-Q 离线检查。该检查覆盖四个金属面的线宽与间距、纳米线线宽与间距、结区线宽，共 11 项。结果范围在项目报告中标记为 `edaq_local_geometry`。报告记录各规则的标记数，违规会令构建返回失败，并保留版图、验网结果及 `main.lyrdb`。

完整上游规则通过 GDSFactory+ 托管。配置并登录 QPDK 项目的 `gfp` 命令后，使用 `run_qpdk_hosted_drc(gds_path, report_path, project="项目标识", process="default")` 显式提交，可选 `default`、`design` 或 `tapeout` 规则配置。QPDK 是通用参考工艺，制造资格由目标工艺另行验证。

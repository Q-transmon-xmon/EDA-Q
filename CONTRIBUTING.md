# 贡献 EDA-Q

新增或删除分发文件时同步 `tools/release_files.txt`。个人验收、运行日志和输出放到项目外。提交前执行 `python -B tools/check_clean.py`，详见[目录维护与分发检查](docs/architecture/repository_hygiene.md)。

从 GitHub 克隆或解压源码后，在根目录创建并激活虚拟环境。项目支持 Python 3.10+，部分原生 PDK 有额外的解释器版本要求。

```sh
python -m venv .venv
```

PowerShell 执行 `.\.venv\Scripts\Activate.ps1`，POSIX shell 执行 `. .venv/bin/activate`。也可以用环境中的 Python 解释器直接执行后续命令。

```sh
python -m pip install -e ".[dev,notebook]"
python tools/check_project.py --quick
```

用相关用例快速迭代，例如 `python -m pytest -o addopts= tests/unit/test_topology_design.py`。提交前执行公共检查入口，日志位于终端显示的项目外目录。涉及原生 PDK 或求解器时，按模块教程安装对应的 extra 与源资源，并运行涉及该后端的用例。[验证指南](docs/development/testing.md)

| 工作 | 源码入口 |
| --- | --- |
| 拓扑与电路映射 | `edaq/topology/` |
| 器件、端子及工艺 | `edaq/devices/`、`edaq/elements/`、`edaq/interfaces/`、`edaq/pdk/` |
| 版图与验网 | `edaq/layout/`、`edaq/export.py`、`edaq/verification.py` |
| 等效电路、电磁场与优化 | `edaq/equivalent_circuit/`、`edaq/electromagnetics/`、`edaq/optimization/` |
| 原生界面、Q36 评审与三维结构 | `edaq/desktop/`、`edaq/renderers/`、[桌面指南](docs/desktop.md) |
| 智能体调用、测试及教程 | `edaq/agent/`、`tests/`、`tools/tests/`、`tutorials/` |

桌面开发使用 `python -m pip install -e ".[dev,desktop]"`。从 `python -m edaq.desktop --q36` 打开评审，运行 `python -m pytest -o addopts= tests/integration/test_desktop_q36.py tests/integration/test_flipchip_v1_provider.py` 检查交互与资源。更改界面文案时同步英文翻译，并检查明暗主题。

产品代码变更需要更新相应 Notebook 的主示例与 `tutorials/api_usage.json`。公开 API 变化时刷新参考清单，审阅改动，重新执行教程并检查执行记录。

```sh
python -B tools/check_tutorials.py --refresh --structure-only
python -B tools/run_tutorials.py
python -B tools/check_tutorials.py --require-execution
```

修改与验证约定见[AGENTS.md](AGENTS.md)。定位模块可从[开发文档](docs/README.md)开始。

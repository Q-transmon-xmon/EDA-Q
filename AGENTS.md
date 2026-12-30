# 开发约定

从根目录的 `README.md` 和 `CONTRIBUTING.md` 开始。使用当前虚拟环境执行 `python -m pip install -e ".[dev,notebook]"` 与 `python tools/check_project.py --quick`。额外依赖见 `docs/development/testing.md`。

| 任务 | 入口 |
| --- | --- |
| 拓扑或连接 | `edaq/topology/`、`edaq/interfaces/` |
| 器件和工艺 | `edaq/devices/`、`edaq/elements/`、`edaq/pdk/` |
| 布局布线和验网 | `edaq/layout/`、`edaq/export.py`、`edaq/verification.py` |
| 计算、仿真和优化 | `edaq/equivalent_circuit/`、`edaq/electromagnetics/`、`edaq/optimization/` |
| 桌面工作台与三维结构 | `edaq/desktop/`、`edaq/renderers/`、`docs/desktop.md` |
| 智能体调用 | `edaq/agent/`、`docs/agents/README.md` |

Flip-Chip V1 产线的倒装设计、工艺规则与加工评审使用[Flip-Chip V1 PDK skill](.agents/skills/flipchip-v1-pdk/SKILL.md)。

先找对应的 `tests/unit/`、`tests/integration/` 和既有示例。原生 PDK 与求解器由本机环境提供，在报告中注明实际执行的后端。

执行需要积累经验的芯片设计或仿真任务时，用 `edaq_harness_plan` 查看历史和检查项，再用 `edaq_harness_run` 执行。校验失败时读取 `result.findings`，核对输入的来源，修正后用同一工作区与 `retry_of` 关联重试。用原任务指定的工艺、后端和容差判断结果。[部署与调用说明](docs/agents/README.md#harness-和-verifier)

- 产品模块变更必须同步 `tutorials/`：更新对应 Notebook 主示例及 `tutorials/api_usage.json`。
- 新增、删除或调整 API 后运行 `python -B tools/check_tutorials.py --refresh`，审阅生成的参考区与清单；不要用刷新清单代替修正文档。
- 当前核心契约共享，源码变化会保守地使全部教程运行记录过期。使用目标用户环境运行 `python -B tools/run_tutorials.py`，再运行 `python -B tools/check_tutorials.py --require-execution`。
- `.ipynb` 源文件清空输出与运行元数据，执行副本放在源码树外；原生 PDK 缺失、重型选项未开启和外部求解器未配置必须明确记录。几何/读回通过不能称为工艺、EM 或制造验收。
- 个人设计、验收材料、智能体会话和生成物写到源码树外。新增或删除分发文件时同步 `tools/release_files.txt`，运行 `python -B tools/check_clean.py`。见[目录维护](docs/architecture/repository_hygiene.md)。请勿修改外部 PDK 源库。

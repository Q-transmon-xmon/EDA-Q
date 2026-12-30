# 验证与用户工作流回归

从仓库根目录使用将来运行 Notebook 的同一 Python 环境：

~~~powershell
python -m pip install -e '.[dev,notebook]'
python tools/check_project.py --quick
python tools/check_project.py --execute-tutorials
~~~

默认入口依次执行 Ruff、Black、tests 与 tools/tests 的全部用例、教程 API 与源码一致性检查和分发清单检查。
--quick 只缩小到单元测试及教程维护测试，不会声称覆盖完整布局。
--execute-tutorials 先重新执行全部 11 本教程，再检查同步记录。
各步日志、JUnit 和覆盖率报告写入终端打印的外部 `check-project/` 目录。参见[目录维护](../architecture/repository_hygiene.md)。
步骤失败返回非零退出码，不用刷新清单掩盖教程或代码错误。

完整原生回归还需要安装对应扩展并配置本地资源：

~~~powershell
python -m pip install -e '.[dev,notebook,metal,kqcircuits,qfoundry]'
$env:EDAQ_QFOUNDRY_PDK = 'C:/work/PDK_QFoundry-main'
$env:EDAQ_KQC_SOURCE = 'C:/work/KQCircuits'
python tools/check_project.py --execute-tutorials
~~~

路径须指向实际 PDK checkout；先参照对应 PDK 教程确认源目录。不在仓库内修改外部源码。
基础安装可以运行拓扑、参数、组件生命周期、计算契约与基本渲染。
缺少原生依赖/源资源的原生用例应明确 skip；最终应检查 pytest 的 skip 原因和教程的 execution.json。
pytest 用项目内 basetemp，避免 Windows 系统临时目录权限问题。

可选的 `--adaptive` 会读取本地 pytest 结果和 Harness 的近期领域反馈，优先运行可能受影响的用例，同时保留本轮所选用例。退出码仍由实际测试结果决定。回归顺序的历史记录保存在 pytest 缓存中。[Harness 和 Verifier](../agents/README.md#harness-和-verifier)

## 用户操作应保持的契约

- 未知参数立即给出组件名、错误参数和可用参数，不可悄悄用缺省值生成错误版图。
- 改参/覆盖失败后，先前受管理的组件、几何、端口与连接仍可使用。
- 删除组件清除所有引用它的 net/容性/场连接，其他器件和网络保持可用。
- 字典/列表参数不共享可变默认值，布尔字符串明确解释。
- 工艺/路由关键尺寸拒绝 NaN、inf 和非正值，mask 标识校验整数范围。
- 基础公开 API 导入不隐式要求原生 PDK，日志输出由宿主应用配置。

这些场景由 tests/unit/core/test_user_workflows.py 和 tests/unit/test_public_api_boundaries.py 回归保护。
具体使用见 03_devices、05_layout_routing、06_pdk、08_other 教程。

tests/integration/test_examples.py 实际启动 01–08 入门脚本，使用无窗口后端和独立临时目录，
检查脚本退出码、输出文件及 GDS 可读性。它可在基础安装中执行，避免教程代码和真实 API 漂移。

## 类型与能力边界

~~~powershell
python -m mypy edaq
python tools/check_project.py --quick --types
~~~

当前源码通过 mypy 全量检查。原生后端边界使用显式 Protocol、Any 适配层和可选依赖声明，
动态 mixin 与上游对象仍在适配层内收敛，产品模块本身保持可检查。
持续集成和本地入口都应保留 --types，避免后续重新引入未声明的动态属性。
运行测试通过证明已覆盖用例的行为，不证明所有器件组合或任意拥塞拓扑均可布线。
几何、连接和 GDS/OASIS 读回验证，也不等同于工艺资格、EM 求解或制造放行。

## 发布验证入口

本工作区提供本地检查入口。发布流水线可调用同一套命令：

- 基础环境运行 `python tools/check_project.py --quick --types`。
- 原生环境运行 `python tools/check_project.py --execute-tutorials --types`。该入口包含单元测试、项目构建、掩膜验网和教程执行。
- 安装 QPDK 插件后，另运行 `python -m pytest -o addopts= plugins/quantum_rf/tests`。
- `EDAQ_KLAYOUT_EXECUTABLE` 指定 KLayout GUI 程序或可运行 DRC 的命令行程序。原厂 DRC 回归会生成可在 KLayout 里定位的违规。项目构建指定 `--drc-executable` 时以通过原厂 DRC 作为成功条件。
- 检查打包时可构建并安装 wheel，再验证依赖和 `edaq-project` 命令。Black、Ruff 与 mypy 的版本由 `dev` 依赖固定。

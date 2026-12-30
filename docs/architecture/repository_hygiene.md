# 目录维护

`edaq/` 保存实现，`examples/` 保存可重复运行入口，`tests/` 保存自动化检查，`tools/` 保存独立核验工具。
`tutorials/` 保存模块 Notebook、API 用法和源码清单，包含 Metal、KQCircuits 与联合优化专题。实现变化必须同步教程并重新执行。维护步骤见 [教程说明](../../tutorials/README.md)。
`docs/` 保存当前架构和开发说明。早期记录可作为独立档案保存。

## 本地工作目录

默认状态目录为 `~/.edaq/workspaces/<项目标识>/`，标识按源码目录的绝对路径计算。设置 `EDAQ_STATE_DIR` 可以指定其他存储位置。从仓库根目录查看当前路径可用以下命令。

```sh
python -B -c "from pathlib import Path; from edaq._paths import state_dir; print(state_dir(Path.cwd()))"
```

示例和核验工具的默认产物进入状态目录的 `artifacts/`，测试报告和日志进入 `check-project/`，教程进入 `tutorials/`。设置 `EDAQ_TUTORIAL_OUTPUT` 可以单独指定项目外教程目录。教程源文件只保留代码、说明和 API 参考。使用 `python -B tools/check_tutorials.py --require-execution` 核对外部执行副本。

请把显式 `--output`、`--directory` 和智能体的 `EDAQ_AGENT_WORKSPACE` 指向独立的项目外工作区。个人验收计划、会话、工艺交付和测试记录不进入源码包。用于自动回归的冻结输入和模型保留在源码中。

## 分发检查

```sh
python -B tools/check_clean.py
python -B tools/check_clean.py --strict
python -B tools/check_clean.py --export ../EDA-Qv4-source.zip
```

清单 `tools/release_files.txt` 每行一个从根目录开始的相对路径，使用正斜杠。清单本身自动包含。增删源码或资源时逐项审阅并同步清单。检查会报告缺失或未登记文件、链接、常见本机路径和带输出的教程。导出只接受项目外的新 ZIP。无需 Git 即可执行，导出前请另行确认第三方资料和工艺数据的分发权限。

开发检查和导出始终跳过根目录的 `.git/`、`.venv/`。普通检查与打包还会跳过已知开发缓存，严格检查会报告这些缓存。直接使用 pip、pytest、编辑器或其他外部工具可能新建缓存。优先使用 `python -B tools/check_project.py --quick`。

## 历史基线

几何重构比较必须提供真实历史基线：

```powershell
python tools/verify_module_refactor.py --baseline C:/path/to/preserved-pre-refactor
```

`--baseline` 指向独立保存的重构前版图，检查按导出文件和掩膜层报告 XOR 差分。

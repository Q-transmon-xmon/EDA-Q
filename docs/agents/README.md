# 智能体调用 EDA-Q

[12 种客户端入口及实测记录](clients.md) · [从六比特版图到双格式读回](../../examples/agents/layout.py) · [中文首页](../../README.zh-CN.md)

源码开发使用根目录的 `AGENTS.md`。本页面向希望让智能体直接调用设计和求解工具的开发者。[贡献指南](../../CONTRIBUTING.md)

```sh
python -m pip install -e ".[agent]"
edaq-agent list
edaq-agent call edaq_capabilities
```

CLI 的 `call` 接受任一已登记的工具，`--input` 接受 UTF-8 JSON 文件，`--input -` 从标准输入读取。MCP 和 CLI 共享同一份参数声明、校验和版本化结果。调用成功返回 `ok=true` 和 `result`，参数或执行失败返回 `ok=false` 和 `error`。批处理还应检查操作自身的物理判据，例如验网结果的 `passed`。默认工作目录为启动位置，可在启动进程的环境中设置 `EDAQ_AGENT_WORKSPACE`。工程和输出路径相对该目录解析。生成类操作使用新的项目文件或输出目录。

| 工具 | 操作 |
| --- | --- |
| `edaq_capabilities` | 查看登记的后端、依赖与资源配置。原生求解报告记录实际运行的后端 |
| `edaq_project_create`、`edaq_project_inspect` | 校验并保存或读取 v1/v2 工程，返回节点数、边数、profile 和工程指纹 |
| `edaq_layout_build`、`edaq_layout_verify` | 从 profile 构建版图，独立读取 GDS 或 OASIS，按需使用已配置的 KLayout DRC |
| `edaq_geosynth_plan` | 用米制几何输入规划 CPW 并检查几何约束 |
| `edaq_circuit_solve` | 使用带单位的 C、L、J 支路网表计算模态或能谱 |
| `edaq_em_solve` | 同步提交 `plate_pair` 双片平板电容模板，返回请求标识、物理量及原生输出位置 |
| `edaq_harness_plan`、`edaq_harness_run` | 预览本地经验，执行并验证上述七项设计与仿真操作 |

```sh
edaq-agent call edaq_project_inspect --input examples/agents/inspect.json
edaq-agent call edaq_circuit_solve --input examples/agents/lc.json
edaq-agent call edaq_em_solve --input examples/agents/plate_pair_comsol.json
```

前两条使用源码包中的输入。第三条需要可运行的 COMSOL，执行前将 `EDAQ_AGENT_WORKSPACE` 指向项目外的独立工作目录，求解文件会写入该目录。原生求解还可按本机安装选择 Palace 或 Ansys。通过启动环境的 `EDAQ_AGENT_PALACE_COMMAND_JSON` 指定 Palace 启动命令数组，或通过 `EDAQ_AGENT_ANSYS_VERSION` 指定 Ansys 版本。版图构建按 profile 读取本机 PDK 设置。需要原生 DRC 时从启动环境读取 `EDAQ_KLAYOUT_EXECUTABLE`。工程输入可参考仓库示例。[2×3 JSON 工程](../../examples/projects/grid_2x3.json)

## 连接客户端

MCP 使用本地 stdio。将命令指向已安装 EDA-Q 的虚拟环境解释器，参数为 `-m edaq.agent.cli mcp`。从工程之外启动客户端时，通过服务器进程环境设置工程根路径。使用绝对解释器路径可以让 GUI 与终端连接同一套依赖。

| 客户端 | 仓库开发入口 | EDA-Q 工具接入 |
| --- | --- | --- |
| Codex | `AGENTS.md` | `codex mcp add edaq -- <Python解释器> -m edaq.agent.cli mcp` |
| Claude Code | `CLAUDE.md` 导入共用规则 | `claude mcp add --transport stdio edaq -- <Python解释器> -m edaq.agent.cli mcp` |
| ZCode | `AGENTS.md` | 在运行配置中开启 `features.mcp`，添加下方的 `mcp.servers.edaq`。[官方说明](https://github.com/zai-org/ZCode/blob/main/apps/zcode-cli/docs/usage/07-mcp.md) |
| Kimi Code CLI、Qwen Code、OpenCode | `AGENTS.md`，另有 `QWEN.md` | 在本机按需配置 stdio。[通用配置模板](config/mcp-servers.json) · [OpenCode 模板](config/opencode.jsonc) |
| Gemini CLI | `GEMINI.md` 导入共用规则 | 使用 `mcpServers` 配置 |
| DeepSeek Harness、Pi、Aider 或其他运行时 | 读取 `AGENTS.md` 或在首轮任务中指定该文件 | 运行时支持 stdio MCP 时采用同一启动命令。提供终端时可直接调用 JSON CLI |

Kimi Code CLI 的 `.kimi-code/mcp.json` 和 Claude Code 的 `.mcp.json` 可按下例设置。替换解释器路径。其他客户端可参考上表与各自的官方配置说明。

```json
{
  "mcpServers": {
    "edaq": {
      "command": "path/to/venv/python",
      "args": ["-m", "edaq.agent.cli", "mcp"]
    }
  }
}
```

ZCode 的运行配置示例。同步原生求解需要给客户端留出足够的调用时间。

```json
{
  "features": {"mcp": true},
  "mcp": {
    "servers": {
      "edaq": {
        "type": "stdio",
        "command": "path/to/venv/python",
        "args": ["-m", "edaq.agent.cli", "mcp"],
        "enabled": true,
        "timeoutMs": 300000
      }
    }
  }
}
```

## 验证范围

`python -m pytest -o addopts= -q tests/unit/test_agent_tools.py` 验证共享参数契约、CLI 和真实 stdio 会话。已通过 CLI 运行 COMSOL 6.3 双平板静电模板，80 µm 网格参数下的 C.1.1 约为 318.29 fF。任意布局到原生仿真的转换、后台作业恢复、QSteer 工具化以及 ZCode 与 DeepSeek Harness 的自主任务通过率属于后续验收范围。

## Harness 和 Verifier

不同的客户端可通过 Python、命令行或本地 MCP 复用同一个工作区的经验。安装上文的 `agent` extra，在工程根启动客户端，或把 `EDAQ_AGENT_WORKSPACE` 指向同一个本地工程目录。开发阶段可以用下面的请求启动一次目标频率核验。

```sh
edaq-agent call edaq_harness_plan --input examples/agents/harness_lc.json
edaq-agent call edaq_harness_run --input examples/agents/harness_lc.json
```

给有 EDA-Q 工具权限的智能体一条可直接使用的指令。

> 读取 examples/agents/harness_lc.json。先用 edaq_harness_plan 查看经验，再用 edaq_harness_run 执行并报告实际频率、通过判据和 run_id。若验证失败，查看 result.findings 和原始设计输入。能够确认修正时，保持原始目标与容差，带上失败的 run_id 作为 retry_of 重新提交。

| 字段 | 用法 |
| --- | --- |
| `tool`、`arguments` | 原 EDA-Q 工具名及其完整 JSON 输入。 `edaq-agent list` 可查看声明 |
| `context` | 自定义隔离键。使用未锁定 PDK 或升级求解器时，可填入实际工艺或求解器版本 |
| `targets` | 电路和 EM 支持按输出名指定 `value`、`unit`、`tolerance`。容差为指定单位下的绝对值 |
| `retry_of` | 同一上下文中仍保留在经验窗口内的失败 `run_id` |

`plan` 返回预检结果、检查顺序、近期风险和历史建议。 `run` 返回底层调用结果、通过或失败判据，以及已通过结果的证据摘要。预检未通过会列出跳过的求解和后续检查。验证失败时 CLI 返回退出码 1，MCP 返回 `isError=true`，JSON 返回 `ok=false` 和 `result`。在 `result` 中读取 `findings`、`run_id` 和 `execution`。如果 `run_id` 为空且报告了 `storage_error`，本次验证结论仍有效，写入经验失败。

Harness 按工具、任务类别、目标和本地策略版本检索经验。一次核验通过生成候选，两组不同输入获得通过后标记为 `verified`，同策略后续遇到反例便撤回。修正建议来自经验证的重试，供智能体结合原始工艺或参数来源判断。相同双片 EM 模板反复运行会累计执行反馈，仍只代表一个几何样本。可复用记录保存在工作区的 `.edaq/experience.sqlite3`。使用 EDA-Q 源码根目录作为工作区时，该文件会放到[外部状态目录](../architecture/repository_hygiene.md)中。记录包括受控参数特征、输入和证据摘要、检查结果、重试关系和耗时。默认在同一任务类别查询最近 256 次，整个工作区最多保留 8192 次。工作区内的经验库由该环境的使用者共同维护。启用一个新的工作区或更换 `context` 可从空白经验开始。

Verifier 每次执行固定检查。近期失败提高相关检查的顺序，并可触发额外复核，例如单岛 LC 的 SI 单位复算、GeoSynth 轨迹的几何复查、同一版图工程的 GDS 与 OASIS 双格式核对。检查随后通过时，历史风险逐步衰减。版图读回覆盖连通性，产线 DRC 的结论取决于是否请求并实际运行该规则集。电磁仿真的当前工具范围为双片平板电容模板。教程展示完整的失败、修正、第二个物理输入通过及建议复用流程。[08 基础与共用 API](../../tutorials/08_other.ipynb)

项目回归可以使用 `python tools/check_project.py --quick --types --adaptive`。该命令按 pytest 失败历史、耗时和 Harness 的近期领域反馈调整所选用例的顺序。完整跑完仍需遵循 pytest 配置和依赖要求。跳过的用例不计为验证通过。[项目验证指南](../development/testing.md)

公开实现参考

- ACE 的经验条目随执行增量汇总。EDA-Q 用结构化重试和多输入核验来晋升经验，并在遇到反例时撤回推荐。[ACE 论文](https://arxiv.org/abs/2510.04618) · [ACE 源码](https://github.com/ace-agent/ace)
- GEPA 将验证反馈用于候选修正。EDA-Q 复用这一思想，以程序生成的检查结果和输入特征差异形成建议。策略本身由本地确定性规则执行。[GEPA 源码](https://github.com/gepa-ai/gepa)
- RETECS 用失败历史、耗时和上次执行情况进行回归优先排序。EDA-Q 采用可复查的衰减评分，在每轮运行全部已选用例。[RETECS 源码](https://github.com/mregorova/RETECS)

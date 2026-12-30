# Using EDA-Q with a coding agent

[English overview](../../README.md) · [中文配置指南](README.md) · [Shared instructions](../../AGENTS.md) · [Process skill](../../.agents/skills/flipchip-v1-pdk/SKILL.md)

## Client setup

Open the checkout as the project root. The first column identifies the client, the second tells it how to load the repository rules, and the third gives a way to invoke design tools. Automatic discovery varies by client version and local trust settings. Explicit instructions work when discovery is unavailable.

| Client | Development instructions | Design tools |
| --- | --- | --- |
| Codex | `AGENTS.md` | `codex mcp add edaq -- python -m edaq.agent.cli mcp` |
| Claude Code | [CLAUDE.md](../../CLAUDE.md) imports the shared rules | `claude mcp add --transport stdio edaq -- python -m edaq.agent.cli mcp` |
| OpenCode | `AGENTS.md` | [Local server template](config/opencode.jsonc) |
| ZCode | `AGENTS.md` | Enable MCP and use the [ZCode configuration](README.md#连接客户端) |
| DeepSeek Harness | Ask it to read `AGENTS.md` in the first turn | Use the JSON CLI in a shell-enabled session |
| Kimi Code CLI | `AGENTS.md` | Configure [stdio](config/mcp-servers.json) in a local `.kimi-code/mcp.json` |
| Qwen Code | [QWEN.md](../../QWEN.md) | Configure a local stdio server or use the CLI |
| Gemini CLI | [GEMINI.md](../../GEMINI.md) | Use [mcpServers](config/mcp-servers.json) |
| GitHub Copilot | [.github/copilot-instructions.md](../../.github/copilot-instructions.md) | Use the CLI in the local terminal |
| Pi | Load `AGENTS.md` in the project context | Use the JSON CLI |
| Aider | Start with `aider --read AGENTS.md` | Run the CLI through the local shell |
| Cursor | Open the root, then reference `AGENTS.md` in chat | Use the CLI or a local stdio server |

Install `python -m pip install -e ".[agent,desktop]"` in a virtual environment. Replace `python` in the server configuration with the absolute path to its interpreter if the client uses a different environment. For a stdio server, the command arguments are `["-m", "edaq.agent.cli", "mcp"]`. A terminal client can use `edaq-agent list` to read the same JSON schemas. Keep local configuration and credentials outside commits.

## Test coverage

The table above records integration routes. Tests below exercise transports and engineering operations. No per-client autonomy rate is inferred from these checks.

| Check | How to reproduce | What to inspect |
| --- | --- | --- |
| CLI | `edaq-agent call edaq_project_inspect --input examples/agents/inspect.json` | The sample has six nodes and seven edges. Check the project revision. |
| MCP | `python -m pytest -o addopts= -q tests/unit/test_agent_tools.py` with the dev and agent extras | A real stdio session lists the same schemas as Python and exercises valid and invalid requests. |
| Layout and mask readback | `python -m examples.agents.layout` | GDSII and OASIS connectivity checks pass on the reference profile. The script prints a new workspace path. |
| Native COMSOL | Run the [plate-pair request](../../examples/agents/plate_pair_comsol.json) following the [solver setup](../../README.md#select-a-backend-and-inspect-evidence) | On COMSOL 6.3 with the example 80 µm mesh setting, the v4 release check returned approximately 318.29 fF for `C.1.1`. Inspect `request_id`, `context.revision`, `backend`, `outputs` and `evidence`. This value comes from the template simulation. |
| Harness and Verifier | `python -m pytest -o addopts= -q tests/unit/test_agent_harness.py` | Check SI recalculation after a units error, promotion on two distinct inputs, cross-session recall and withdrawal after a counterexample. |

For an external workspace, set `EDAQ_AGENT_WORKSPACE` to the same absolute directory in each client. Project and output paths in a request resolve inside that directory. The CLI's `--input` file is read from the shell's working directory. For example, from the checkout in PowerShell, run the following after installing the COMSOL extra and configuring the solver.

```powershell
$env:EDAQ_AGENT_WORKSPACE = Join-Path $HOME ("edaq-work-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $env:EDAQ_AGENT_WORKSPACE
edaq-agent call edaq_em_solve --input examples/agents/plate_pair_comsol.json
```

For a POSIX shell, use `export EDAQ_AGENT_WORKSPACE="$(mktemp -d)"` before the same command. Leave the variable unset when inspecting examples in the repository root. The agent server reads environment settings at launch.

Use `EDAQ_KLAYOUT_EXECUTABLE` for KLayout, `EDAQ_AGENT_ANSYS_VERSION` for Ansys and `EDAQ_AGENT_PALACE_COMMAND_JSON` for the Palace command array when needed. Discovering a module does not establish that a solver, its license or a process deck is operational.

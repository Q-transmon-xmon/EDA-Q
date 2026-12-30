# EDA-Q Desktop · Windows x64 本地验证版

## 安装和卸载

将整个 ZIP 解压到较短的本地目录，保留解压目录。双击 `Install.cmd` 为当前用户安装，完成后从开始菜单打开 **EDA-Q Desktop**，也可运行 `%LOCALAPPDATA%\Programs\EDA-Q Desktop\EDA-Q.cmd`。无需另装 Python、管理员权限或联网。直接打开解压目录中的 `EDA-Q.cmd` 可试用。关闭所有实例后，从同一解压目录运行 `Uninstall.cmd`。安装器拒绝覆盖已有目录，升级前请先用原版本卸载。

Open the extracted folder and run **Install.cmd**. Launch **EDA-Q Desktop** from Start. The kit runs offline and includes Python. Keep this folder for **Uninstall.cmd**. To try the app without installation, use **EDA-Q.cmd**. Click **EN** in the top right corner or select **设置与外观 → 界面语言 → English**. Use **Preferences → Theme** to select **Light** or **Dark**.

- 选择“设置与外观 → 环境诊断”检查运行时、显示器、写入权限和可选工具。复制报告前留意其中的本机路径。
- 使用“文件 → 新建工程”选择参考工艺，按 Ctrl+S 保存，Ctrl+O 重开，F5 生成，F6 回读，Ctrl+E 导出。以上均为默认键位。参考工艺缺少实际约瑟夫森结，结果仅供功能验证。
- 在“分析 → Q36 设计评审”中打开内置的 Flip-Chip V1 快照。离线构建默认安装二维桌面依赖，三维查看还需要 VTK 和 mapbox-earcut。
- 外部产线 PDK、KLayout 独立主程序、Ansys、COMSOL、Palace 及其许可证不随包提供。外部工具适配、QFoundry 与机器学习的额外 Python 依赖请按仓库指南在独立开发环境中安装。
- 快捷键、语言、外观和自动恢复快照默认存放于用户目录 `.edaq/workspaces/<工作区标识>/desktop`。安装版与源码版按位置隔离。卸载保留用户工程、个人状态和修改过的文件。用 `Install.cmd --target "D:\Apps\EDA-Q"` 安装到自选新目录时不添加开始菜单入口，卸载使用相同的 `--target`。
- 运行中的桌面进程以操作系统文件锁保护它正在使用的私有 Python 运行时。安装和卸载在独占锁可用前不开始修改。出现“运行中”错误时，先关闭该安装目录启动的所有 EDA-Q Desktop 进程，再重试。安装器不覆盖既有安装。需要使用新版时，先按原版本的卸载入口移除，再运行新包中的安装器。
- 未处理的 Python 异常和线程异常记录在用户状态目录 `desktop/logs/`，不发送到网络。单个日志轮转上限为 256 KiB，最多保留 10 个 Python 进程会话。原生崩溃的故障处理文件单独存放。日志可能包含异常信息及本机路径，收集和外发前应检查内容。

## 复现构建

在干净的 Windows x64 CPython 3.12 环境安装 uv，准备 [GNU LGPL v3 许可正文](https://www.gnu.org/licenses/lgpl-3.0.txt)。在仓库根目录执行以下命令，输出文件必须在源码树外且尚不存在。依赖已在 uv 缓存时可加 `--offline`。

```powershell
python -B tools/build_desktop.py ..\EDA-Q-win64.zip --lgpl ..\LGPL-3.0.txt
```

使用 `tools/desktop_windows.txt` 固定第三方包版本，使用 `tools/release_files.txt` 中的产品代码和资源构建 wheel。仅复制 CPython 运行库、标准库和独立安装的依赖。源码目录、虚拟环境、开发机设置、历史和研究数据均不作为打包输入。安装时逐文件校验 SHA-256。清单校验用于检查损坏，正式发布还应提供可信渠道的签名和校验值。

## 第三方声明与公开发布前检查

EDA-Q 自有源码按 [MIT](../LICENSE) 分发。对外发布含运行时的离线安装包前，须核对版权主体、工艺资料与所含模型的分发授权。包内 `licenses/packages.json` 记录依赖版本、作者声明的许可信息和项目链接，原始声明保留在各包及其 dist-info 中。CPython 许可位于 `runtime/LICENSE.txt`。

- PySide6-Essentials 和 Shiboken6 6.8.3 的元数据列出 LGPLv3、GPLv2 或 GPLv3。Qt 以独立动态库提供。请核对实际随包的每个 Qt 模块和插件、第三方声明、替换与重新链接权利以及对应源码的提供方式。[Qt 许可说明](https://doc.qt.io/qt-6/licensing.html)
- KLayout Python 绑定 0.30.14 随包附 GPLv3 文本。分发前应核对组合发行的 GPL 义务及兼容性，提供对应版本完整源码和构建说明，或采用获得授权的发行方案。[KLayout 项目](https://github.com/KLayout/klayout)
- `licenses/LGPL-3.0.txt` 与 `licenses/GPL-3.0.txt` 包含许可正文。还需逐项审查 NumPy、Pyogrio、PyProj 等依赖内嵌的原生库、数据及运行库的再分发条款。此清单不构成已取得商业发布许可的结论。

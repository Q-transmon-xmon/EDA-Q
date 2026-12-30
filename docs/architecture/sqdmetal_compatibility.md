# SQDMetal 器件目录

在启用 Quantum Metal 的环境中，将 `EDAQ_SQDMETAL_SOURCE` 设为 SQDMetal checkout 或 `SQDMetal` 包目录，也可将路径传入 `SQDMetalProvider`。目录扫描识别原生 `QComponent`，使用 `sqdmetal.<模块>.<类>` 作为器件标识，同时保留同一 Metal 运行时的器件。目录发现只读取源码。构建 Xmon 等独立模块时，适配器直接执行其原始文件。依赖其它 SQDMetal 模块的器件通过上游正常包导入，需具备相应的上游环境。

`SQDMetalProvider` 接受自定义 `Technology`。使用默认工艺时，层号和 CPW 参数用于几何审阅。教程验证原生 Xmon 的四个端口、SI 米制 WKB 快照、导体和开槽在 GDS 与 OASIS 中的逐层读回。当前验证环境为 SQDMetal 0.0.1.dev1 源码与 Quantum Metal 0.9.0。目录包含 74 个候选器件，原生构建验证覆盖 Xmon。仿真与工艺资格需要独立证据。

示例见 [PDK 教程](../../tutorials/06_pdk.ipynb)。

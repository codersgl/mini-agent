# desktop

桌面壳（桌面应用外壳）预留目录，目前为空占位。

计划在此放置一个轻量桌面壳，复用与 CLI / Web 相同的后端（`bootstrap.build_agent()`），
只负责窗口与 I/O 适配，不修改 `core/`。详见
[`src/mini_agent/interfaces/README.md`](../src/mini_agent/interfaces/README.md)。

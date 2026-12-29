# GhostXPS 插件

[插件清单](sps.json) · [独立科学引擎](../README.md) · [构建说明](../../docs/development/README.md)

在此目录用 Node.js 24.16.0 执行 `npm run build`。独立 GUI 的开发入口为 `node local-gui.mjs`。只在本机启动回环服务，关闭时释放计算进程。独立入口不具有 SPS 的沙箱。

SPS v1 入口由 run 调用本插件内的解释器和 runner.py。宿主创建工作目录，按本次授权提供 request.json 和 input-N，计算后读取 response.json。页面与 Agent 操作共享工程状态。禁止将开发环境、验证素材或用户文档装入插件。

运行时异常和用户取消不能覆盖旧结果。更新与回退前由宿主保护运行中的任务和未保存工程。Linux 旧发行物与版本专项验证记录保留在本机。其他系统的独立运行验证不代表 SPS 宿主联合验收通过。

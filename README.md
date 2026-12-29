# GhostFamily

GhostFamily 在同一仓库维护可独立运行的科研工具及其 SPS 插件。计算和数据处理留在本机。

| 插件 | 能力 | 独立入口 |
| --- | --- | --- |
| [GhostFTIR](ghostftir/README.md) | 红外光谱读取、基线、寻峰、比较、拟合与导出 | CLI、Python API |
| [GhostXPS](ghostxps/README.md) | 原生 XPS 输入、参考查询、拟合、全谱候选与定量 | CLI、Python API、本地 GUI |

每个插件单独锁定科学依赖和测试条件。用户可只安装自己需要的插件。当前为私有开发仓库，候选构建不代表已正式发行或通过全部实谱验收。

- [架构与平台边界](docs/architecture/README.md)
- [开发和新增插件](docs/development/README.md)
- [P0–P6 验收记录](docs/validation/2026-12-29-p0-p6.md)
- [交接索引](docs/handoffs/README.md)
- [第三方许可](THIRD_PARTY.md)
- [自有代码 MIT 许可](LICENSE)

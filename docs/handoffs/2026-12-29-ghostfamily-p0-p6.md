# GhostFamily P0–P6 交接

2026-12-29。私有仓库 [miaodongli/GhostFamily](https://github.com/miaodongli/GhostFamily)。自有代码 MIT，第三方许可见[单独说明](../../THIRD_PARTY.md)。

## 当前状态

- main 已纳入候选源码 [270d32854450](https://github.com/miaodongli/GhostFamily/commit/270d32854450dceea98569afbb3e3c026703af64)。本记录随独立文档提交合回 main。候选构建记录始终引用实际源码提交。交付后没有本轮待提交的程序改动。
- FTIR 插件 1.0.1、引擎 0.2.0，XPS 插件与引擎 0.1.0。构建器 1.0.0。两个插件各自锁定 CPython 3.11.15、NumPy 2.4.6、SciPy 1.17.1、Matplotlib 3.11.2。原有环境和历史包均保留。XRD 仍是未开发的预留项目。
- [FTIR 三项](https://github.com/miaodongli/GhostFamily/actions/runs/52494477326)和 [XPS 三项](https://github.com/miaodongli/GhostFamily/actions/runs/52494518265)分别手动触发、全部通过。覆盖 Linux x64、原生 Windows x64、macOS ARM64。失败轮次、修复、原生应用与成品范围、构建体积和科学判据详见[验收记录](../validation/2026-12-29-p0-p6.md)。
- 6 份独立包、2 份 Linux SPS v1 完整包均已构建和原生复验。Windows 另在本机独立重建，两份 ZIP 的摘要、文件清单和构建记录一致。Linux 只读共享 4 组组件的实验可少存 153.02 MiB，完整包仍然各自独立。两方向依赖变更实验均通过。

## 本地位置与重建

在原工作区查看 `artifacts/270d32854450/README.md` 和 `SHA256SUMS`。子目录按插件、平台及 standalone 或 sps 分开，选择对应平台的独立包并解压至专属目录。仓库与云端报告均不含候选二进制包。原有历史包仍在各插件原输出目录，严禁按相同版本号直接覆盖。请通过 SHA-256 区分同名历史包。

- `.gf-local/p0/` 有重构前源码留档、旧锁、环境摘要和合成测试日志。原工作区的 `.venv` 与 XPS 的 `.python` 未移除。开发用各自的 `.venv-uv`。
- `.gf-local/host-tools/bin/uv` 是项目隔离工具。启动开发终端时可临时加入 PATH。`.gf-local/inputs/` 保留实际校验过的运行时和 wheel，客户无需这些构建输入。
- `.gf-local/clean-270d32854450/` 和 `.gf-local/windows-270d32854450/` 留有本机报告。`.gf-local/ci-270d32854450/` 有已核对的原生报告副本。`.gf-local/ftir-controls/`、`change-*-270d32854450.log` 和 `overlay-270d32854450.json` 记录对照与拆分结果，后两类文件也在 .gf-local 下。WSL 试打包已清理。Windows 的临时测试副本因自动审批拒绝清理而保留，未作为运行依赖。
- 如需复验，先核对工作区、分支和已有改动，使用指定提交的独立检出，按[开发指南](../development/README.md)操作。日常提交只暂存本次审核过的文件。更新公共构建工具要保留旧版可重建性，新增插件不应更改其他插件的科学代码。

## 停点和未通过项

停止在 P6。没有正式标签、GitHub Release、PyPI 发布或公开市场。没有签名、公证或物理设备上的 macOS 人工交互验收。没有进行任何真实 SPS 宿主联合安装、运行、升级、回退、组件回收或服务操作。独立命令和模拟宿主通过的范围不可外推。Windows 的离线审计未覆盖所有原生系统调用。

FTIR 冻结保留组的峰位、面积、边界风险提示仍有三项未通过。XPS 的 BAM 结合能和同条件科学等效性仍待独立验证。不要通过调宽阈值、修改坐标或改动冻结真值消除失败。实谱和仪器文件仍需另行授权并限定在本机。

未来如获授权，先对照[架构边界](../architecture/README.md)决定目标。需要定位复现时可用 diagnosing-bugs，继续交接可用 handoff，仍将记录写入本目录。交接本身不启动 P7 或 P8。不要自动发布、修改宿主、迁移 GhostPen、开放第三方导入、开发新插件或开始 Agent 创造模式。
